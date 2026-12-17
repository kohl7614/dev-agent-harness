from deepagents import FilesystemPermission

REVIEWER_PERMISSIONS = [
    FilesystemPermission(operations=["write"], paths=["/**"], mode="deny"),
]
# 在 create_deep_agent(..., permissions=REVIEWER_PERMISSIONS) 使用
# 注意：permissions 设了即完全替换父规则
