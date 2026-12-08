class ArchiveError(ValueError):
    def __init__(self, code, offset=None, row=None, detail=None):
        super().__init__(code)
        self.code = code
        self.offset = offset
        self.row = row
        self.detail = detail

    def report(self):
        result = {"code": self.code, "offset": self.offset, "row": self.row}
        if self.detail is not None:
            result["detail"] = self.detail
        return result
