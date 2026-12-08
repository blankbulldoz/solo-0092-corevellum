from struct import Struct

MAGIC = b"CRVL"
FRAME_TAG = b"R!"
INDEX_TAG = b"CX"
HEADER = Struct("<4sBBH")
FRAME = Struct("<2sIHHBI")
INDEX_HEAD = Struct("<2sH")
INDEX_ITEM = Struct("<HII")
CHECK = Struct("<I")
VERSIONS = (1, 2)
PLAIN = 0
COMPRESSED = 1
