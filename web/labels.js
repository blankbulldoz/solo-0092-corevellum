export const errors = {
  magic: '卷标识无法识别', version: '不支持的格式代际', header_shape: '卷头记录数或岩芯名长度不合法',
  core: '岩芯名不合法', truncated: '卷字节提前结束', frame_header: '记录标记或编号不符',
  depth: '深度超出范围', sample_count: '样点数超出范围', depth_order: '记录深度重叠或顺序错误',
  volume_budget: '卷样点数超出上限', encoding: '当前格式无法使用所选编码', stored_size: '存储长度超出记录上限',
  frame_checksum: '记录校验不符', decoded_size: '实际样点长度与声明不符', compressed_stream: '压缩内容无法读取',
  compressed_boundary: '压缩内容未在指定边界结束', catalog_header: '卷末目录标识或数量不符',
  catalog_checksum: '卷末目录校验不符', catalog_mapping: '卷末目录与记录边界不符', trailing_bytes: '卷末目录之后还有字节',
  packet_budget: '输入超过服务接收上限', unverified_row: '此记录尚未经核实', window: '选读超出本记录或点数上限',
  different_core: '两卷必须属于同一根可识别的岩芯', request_json: '扫描行 JSON 格式有误', samples: '扫描行样点格式有误',
  embedded_volume: '对照卷读入失败', incomplete_volume: '整卷核验通过后可以转码', query: '请求参数格式有误',
  sample_name: '找不到该样卷', body_timeout: '读取上传内容超时', body_length: '上传长度不符',
  embedded_receipt: '寄件凭单读入失败',
  busy: '处理队列已满，稍后重试', not_found: '找不到该页面', transport: '请求失败'
};

export const decisions = {
  same: '一致', changed: '有差异', left_only: '仅原卷', right_only: '仅对照卷',
  left_unconfirmed: '原卷未核实', right_unconfirmed: '对照卷未核实'
};

export const reconciliations = {
  exact: '原封原字节', equivalent: '相同读数的另一种表示', mismatch: '读数不相符',
  receipt_identity_missing: '寄件凭单缺少身份字段', receipt_identity_invalid: '寄件凭单身份字段不可用',
  receipt_unverified: '寄件凭单未核实完整', receipt_inconsistent: '寄件凭单身份事实自相矛盾',
  volume_unverified: '收件卷未核实完整'
};

export const facts = {volume_id: '卷字节身份', readings_id: '读数身份', core: '岩芯名',
                     version: '格式代际', byte_count: '卷字节数'};
