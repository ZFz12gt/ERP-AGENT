/** 后端字段名 → 中文标签。没登记的原样显示（不猜业务含义）。 */
export const FIELD_LABELS: Record<string, string> = {
  // 订单
  orderNumber: "订单号",
  totalAmount: "订单总额",
  status: "状态",
  remark: "备注",
  orderDetail: "订单明细",
  orderId: "订单ID",
  // 零件
  partId: "零件ID",
  partCode: "零件编码",
  partName: "零件名称",
  model: "型号",
  specification: "规格",
  category: "分类",
  unit: "单位",
  quantity: "数量",
  unitPrice: "单价",
  purchasePrice: "采购价",
  suggestedRetailPrice: "建议零售价",
  stockWarningValue: "安全库存",
  // 供应商
  supplierId: "供应商ID",
  supplierName: "供应商名称",
  creditRating: "信用评级",
  contactPerson: "联系人",
  phone: "电话",
  supplyCapacity: "供货能力",
  // 其它
  intent: "意图",
  missingFields: "缺少字段",
};

export const labelOf = (key: string): string => FIELD_LABELS[key] ?? key;

/** 工具名 → 中文动作。审批卡的“需要您确认：xxx”靠它，不直接给 order_create。 */
export const TOOL_LABELS: Record<string, string> = {
  order_create: "创建采购订单",
  order_update: "修改采购订单",
  order_update_status: "变更订单状态",
  request_order_info: "补充订单信息",
};

export const toolLabelOf = (name?: string): string =>
  name ? (TOOL_LABELS[name] ?? name) : "";

/** 后端有些参数是"整段 JSON 塞进字符串"（如 order_data），先尝试解析。 */
export function parseJsonString(value: unknown): unknown {
  if (typeof value !== "string") return value;
  const s = value.trim();
  if (!s.startsWith("{") && !s.startsWith("[")) return value;
  try {
    return JSON.parse(s);
  } catch {
    return value;
  }
}

/**
 * 把工具参数摊平成可读行：
 * - 只有一个 `*_data` 键且值是 JSON 字符串 → 摊平成里面的字段
 * - 其余原样
 */
export function flattenFields(data: Record<string, unknown>): [string, unknown][] {
  const entries = Object.entries(data ?? {});
  if (entries.length !== 1) return entries;
  const [key, raw] = entries[0];
  const parsed = parseJsonString(raw);
  if (
    key.endsWith("_data") &&
    parsed &&
    typeof parsed === "object" &&
    !Array.isArray(parsed)
  ) {
    return Object.entries(parsed as Record<string, unknown>);
  }
  return entries;
}

function scalar(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "boolean") return value ? "是" : "否";
  return String(value);
}

/** 值 → 一行中文，不输出裸 JSON。数组给条数，对象摊成 `字段: 值；…`。 */
export function formatFieldValue(value: unknown): string {
  const parsed = parseJsonString(value);
  if (Array.isArray(parsed)) return `共 ${parsed.length} 项`;
  if (parsed && typeof parsed === "object") {
    return Object.entries(parsed as Record<string, unknown>)
      .map(([k, v]) => `${labelOf(k)}: ${scalar(parseJsonString(v))}`)
      .join("；");
  }
  return scalar(parsed);
}
