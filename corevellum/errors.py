class ArchiveError(ValueError):
    def __init__(self, code, offset=None, row=None, details=None):
        super().__init__(code)
        self.code = code
        self.offset = offset
        self.row = row
        self.details = details

    def report(self):
        result = {"code": self.code, "offset": self.offset, "row": self.row}
        if self.details:
            result.update(self.details)
        return result
