class ArchiveError(ValueError):
    def __init__(self, code, offset=None, row=None, details=None):
        super().__init__(code)
        self.code = code
        self.offset = offset
        self.row = row
        # 业务级诊断（例如合卷冲突深度清单）；随错误信封一起返回，不改变既有字段。
        self.details = details

    def report(self):
        report = {"code": self.code, "offset": self.offset, "row": self.row}
        if self.details is not None:
            report["details"] = self.details
        return report
