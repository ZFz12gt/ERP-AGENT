"use client";

import { flattenFields, formatFieldValue, labelOf } from "@/lib/fieldLabels";

interface Props {
  data: Record<string, unknown>;
  /** 行分隔线颜色，配色跟随外层卡片 */
  className?: string;
}

/** 审批 / 补充信息共用的字段表：中文标签 + 中文取值，不输出裸 JSON。 */
export default function KeyValueTable({ data, className = "" }: Props) {
  const rows = flattenFields(data);
  if (rows.length === 0) return null;

  return (
    <table className={`w-full text-xs ${className}`}>
      <tbody>
        {rows.map(([key, value]) => (
          <tr key={key} className="border-b border-black/5 last:border-0">
            <td className="py-1.5 pr-3 text-gray-500 font-medium whitespace-nowrap align-top">
              {labelOf(key)}
            </td>
            <td className="py-1.5 text-gray-800 break-words">
              {formatFieldValue(value)}
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
