"""sandbox/docker_sandbox.py —— 自托管加固容器沙箱（实现 BaseSandbox 的四个成员）

依赖：本机装好 Docker。

导入路径（官方确认）：
    from deepagents.backends.sandbox import BaseSandbox
    from deepagents.backends.protocol import (
        ExecuteResponse, FileUploadResponse, FileDownloadResponse
    )

整体设计
--------
容器在创建期就以加固参数起好并常驻（sleep infinity），
本类的四个成员通过 docker 命令操作那个容器：
    - id              → 容器名，用于外部识别
    - execute         → docker exec 跑命令
    - upload_files    → tar 流写进容器（rootfs 只读，docker cp 写不进去）
    - download_files  → docker cp 把容器文件拷出来读字节

同步 vs 异步
-----------
本类只实现同步方法（subprocess.run）。
BaseSandbox 基类会用 asyncio.to_thread 自动把它们包成异步版本（aexecute 等），
所以 agent 走 ainvoke 时不会阻塞事件循环，调用方无需关心线程细节。
"""
from __future__ import annotations

import io
import tarfile
import subprocess
from pathlib import PurePosixPath

from deepagents.backends.sandbox import BaseSandbox
from deepagents.backends.protocol import (
    ExecuteResponse,
    FileUploadResponse,
    FileDownloadResponse,
)

from infra.logging import get_logger

logger = get_logger()


class DockerSandbox(BaseSandbox):
    """在一个加固 Docker 容器里执行命令、传输文件。

    本类只负责"使用"容器（执行命令、上传下载文件），
    容器的"生死"（创建、seed、销毁）由 docker_manager.py 负责。
    """

    def __init__(self, container_id: str, workdir: str = "/home/agent"):
        """
        参数
        ----
        container_id : str
            容器名称或 ID，由 docker_manager.create_one_sandbox() 生成，
            格式如 "syc-sbx-a1b2c3d4e5f6"。
        workdir : str
            容器内的默认工作目录，execute 执行命令时会 cd 到这里。
            默认 /home/agent，与 docker_manager 中 tmpfs 挂载点一致。
        """
        self.container_id = container_id
        self.workdir = workdir

    # ---------- 必须实现 1：唯一标识 ----------

    @property
    def id(self) -> str:
        """返回容器名作为沙箱的唯一标识，供框架层做路由和日志关联。"""
        return self.container_id

    # ---------- 必须实现 2：执行命令（同步）----------

    def execute(self, command: str, *, timeout: int | None = None) -> ExecuteResponse:
        """在容器里跑一条 shell 命令，返回 ExecuteResponse。

        参数
        ----
        command : str
            要执行的 shell 命令字符串，会传给容器内的 sh -lc 执行。
            sh -l 表示以 login shell 启动，会加载 /etc/profile 等环境变量；
            -c 表示后面跟的是要执行的命令字符串。
        timeout : int | None
            命令超时秒数。超时后 subprocess.run 会抛 TimeoutExpired 异常，
            防止恶意代码（如死循环）无限占用资源。None 表示不限时。

        返回
        ----
        ExecuteResponse
            - output    : 命令输出文本（stdout + stderr 合并）
            - exit_code : 进程退出码，0 表示成功
            - truncated : 输出是否被截断
        """
        # docker exec -w 指定在容器内哪个目录下执行命令
        # sh -lc 把 command 当作一整条 shell 命令来跑，支持管道、重定向等语法
        proc = subprocess.run(
            ["docker", "exec", "-w", self.workdir, self.container_id, "sh", "-lc", command],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
        )

        # 解码输出文本，遇到无法解码的字节用 U+FFFD (�) 替换，不会抛异常
        text = proc.stdout.decode("utf-8", errors="replace")

        # 判断是否需要截断：如果输出超过 8000 字符，只保留最后 8000 字符
        # 保留尾部而非头部，因为尾部通常包含错误信息和最终结果，对 agent 更有用
        # 这样做也避免巨量输出灌爆 LLM 的上下文窗口
        truncated = len(text) > 8000

        return ExecuteResponse(
            output=text[-8000:],
            exit_code=proc.returncode,
            truncated=truncated,
        )

    # ---------- 必须实现 3：上传文件 ----------

    def upload_files(self, files: list[tuple[str, bytes]]) -> list[FileUploadResponse]:
        """把文件内容写进容器。write_file / edit_file 等高层操作底层都依赖这个方法。

        参数
        ----
        files : list[tuple[str, bytes]]
            每个元素是 (容器内绝对路径, 文件字节内容)。
            例如 [("/home/agent/app/main.py", b"print('hello')")]

        返回
        ----
        list[FileUploadResponse]
            与输入一一对应的结果列表。每个元素包含 path 和可选的 error 字段。
            支持部分成功：某个文件上传失败不影响其他文件，也不抛异常。

        实现思路
        --------
        根文件系统是只读的（--read-only），docker cp 会直接拒绝写容器 rootfs；
        唯一可写的是工作目录 tmpfs。因此这里把全部文件打成 tar，通过 stdin
        交给容器里的 GNU tar 解包，用 uid 1000 写入 /home/agent。
        """
        if not files:
            return []

        workdir = self.workdir.rstrip("/")
        allowed = [workdir, "/tmp"]
        groups: dict[str, list[tuple[str, bytes]]] = {}
        results: dict[str, FileUploadResponse] = {}

        for path, content in files:
            if not path.startswith("/") or ".." in PurePosixPath(path).parts:
                results[path] = FileUploadResponse(path=path, error="invalid_path")
                continue
            root = next((r for r in allowed if path.startswith(r + "/")), None)
            if root is None:
                results[path] = FileUploadResponse(path=path, error="outside_workspace")
                continue
            groups.setdefault(root, []).append((path, content))

        for root, group in groups.items():
            buf = io.BytesIO()
            dirs = set()
            with tarfile.open(fileobj=buf, mode="w") as tar:
                for path, _ in group:
                    parent = PurePosixPath(path).parent
                    while str(parent) != root and str(parent) != "/":
                        dirs.add(str(parent)[len(root) + 1:])
                        parent = parent.parent
                for directory in sorted(dirs):
                    info = tarfile.TarInfo(name=directory + "/")
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    info.uid = info.gid = 1000
                    info.uname = info.gname = "agent"
                    tar.addfile(info)
                for path, content in group:
                    info = tarfile.TarInfo(name=path[len(root) + 1:])
                    info.size = len(content)
                    info.mode = 0o644
                    info.uid = info.gid = 1000
                    info.uname = info.gname = "agent"
                    tar.addfile(info, io.BytesIO(content))
            try:
                proc = subprocess.run(
                    ["docker", "exec", "-i", "-u", "1000", self.container_id,
                     "tar", "-x", "-C", root],
                    input=buf.getvalue(),
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                )
                err = None if proc.returncode == 0 else (
                    proc.stdout.decode("utf-8", errors="replace") or "upload_failed"
                )
            except Exception as e:  # noqa: BLE001
                err = str(e)
            for path, _ in group:
                results[path] = FileUploadResponse(path=path, error=err) if err else FileUploadResponse(path=path)
        return [results[path] for path, _ in files]

    # ---------- 必须实现 4：下载文件 ----------

    def download_files(self, paths: list[str]) -> list[FileDownloadResponse]:
        """从容器读出指定路径的文件字节。

        参数
        ----
        paths : list[str]
            容器内的绝对路径列表，例如 ["/home/agent/app/main.py"]

        返回
        ----
        list[FileDownloadResponse]
            与输入一一对应的结果列表。每个元素包含 path、content（bytes 或 None）
            和可选的 error 字段。
            支持部分成功：某个文件下载失败不影响其他文件，也不抛异常。

        实现思路
        --------
        容器根文件系统是只读的，docker cp 在部分 Docker 版本会拒绝操作；
        直接以 uid 1000 执行 `cat <path>` 把文件字节从 stdout 读出来。
        """
        results: list[FileDownloadResponse] = []

        for path in paths:
            try:
                proc = subprocess.run(
                    ["docker", "exec", "-u", "1000", self.container_id, "cat", path],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                if proc.returncode == 0:
                    results.append(FileDownloadResponse(path=path, content=proc.stdout))
                else:
                    results.append(
                        FileDownloadResponse(path=path, content=None, error="file_not_found")
                    )

            except Exception as e:  # noqa: BLE001
                # 协议要求：部分成功，不抛异常
                results.append(FileDownloadResponse(path=path, content=None, error=str(e)))

        return results
