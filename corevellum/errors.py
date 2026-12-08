class ArchiveError(ValueError):
    def __init__(self, code, offset=None, row=None):
        super().__init__(code)
        self.code = code
        self.offset = offset
        self.row = row

    def report(self):
        return {"code": self.code, "offset": self.offset, "row": self.row}
