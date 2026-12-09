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
  bin_range: '分档范围、档宽或档数上限不合法',
  busy: '处理队列已满，稍后重试', not_found: '找不到该页面', transport: '请求失败'
};

export const binCoverage = {
  observed: '已读强度',
  gap: '已知空档',
  unknown: '待核实',
  mixed: '跨覆盖状态'
};

export const decisions = {
  same: '一致', changed: '有差异', left_only: '仅原卷', right_only: '仅对照卷',
  left_unconfirmed: '原卷未核实', right_unconfirmed: '对照卷未核实'
};
