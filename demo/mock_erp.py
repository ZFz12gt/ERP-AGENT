# -*- coding: utf-8 -*-
"""演示用假 ERP（127.0.0.1:8081）。

只实现 MCP 工具真正读到的几个接口，供应商/零部件/库存全是虚构数据，用于在没有真实
ERP 后端时跑通「查询 → 分析 → 审批 → 下单」全链路。它不是 ERP 行为契约：接口字段以
backend/src/mcp_server/tools/ 里的调用为准。

    python demo/mock_erp.py          # 独立启动
    ./start_local.sh --demo          # 连同 MCP / 后端一起起
"""
import uvicorn
from fastapi import FastAPI, Request

app = FastAPI()

PARTS = {
    1: {"id": 1, "partCode": "P-1001", "name": "火花塞", "model": "NGK-CR8E",
        "specification": "M10x1.0", "unit": "个", "purchasePrice": 12.5,
        "suggestedRetailPrice": 25.0, "stockWarningValue": 50, "supplierId": 1,
        "category": "点火系统", "description": "通用火花塞"},
    2: {"id": 2, "partCode": "P-1002", "name": "刹车片", "model": "BP-220",
        "specification": "前轮", "unit": "套", "purchasePrice": 68.0,
        "suggestedRetailPrice": 129.0, "stockWarningValue": 30, "supplierId": 2,
        "category": "制动系统", "description": "陶瓷刹车片"},
}
SUPPLIERS = {
    1: {"id": 1, "name": "华信汽配", "status": 1, "creditRating": "A",
        "contactPerson": "张伟", "phone": "13800000001", "supplyCapacity": "月供 5000 件"},
    2: {"id": 2, "name": "恒达摩擦材料", "status": 1, "creditRating": "B",
        "contactPerson": "李芳", "phone": "13800000002", "supplyCapacity": "月供 3000 套"},
}
INVENTORY = [
    {"id": 1, "partId": 1, "partName": "火花塞", "quantity": 35, "safeStock": 50,
     "warehouseLocation": "A-01-03"},
    {"id": 2, "partId": 2, "partName": "刹车片", "quantity": 120, "safeStock": 30,
     "warehouseLocation": "B-02-01"},
]


def ok(data=None):
    return {"code": 200, "message": "success", "data": data}


@app.get("/api/parts/get/{part_id}")
async def part_get(part_id: int):
    return ok(PARTS.get(part_id, {}))


@app.get("/api/parts/search")
async def part_search(name: str = ""):
    return ok([p for p in PARTS.values() if name in p["name"]])


@app.get("/api/parts/page")
async def part_page(current: int = 1, size: int = 10):
    return ok({"records": list(PARTS.values()), "total": len(PARTS),
               "current": current, "size": size})


@app.get("/api/inventory/check")
async def inventory_check():
    return ok(INVENTORY)


@app.get("/api/inventory/page")
async def inventory_page(current: int = 1, size: int = 10):
    return ok({"records": INVENTORY, "total": len(INVENTORY),
               "current": current, "size": size})


@app.get("/api/inventory/warning")
async def inventory_warning():
    return ok([i for i in INVENTORY if i["quantity"] < i["safeStock"]])


@app.get("/api/suppliers/page")
async def supplier_page(current: int = 1, size: int = 10):
    return ok({"records": list(SUPPLIERS.values()), "total": len(SUPPLIERS),
               "current": current, "size": size})


@app.get("/api/suppliers/get/{sid}")
async def supplier_get(sid: int):
    return ok(SUPPLIERS.get(sid, {}))


@app.get("/api/orders/page")
async def order_page(current: int = 1, size: int = 10):
    return ok({"records": [], "total": 0, "current": current, "size": size})


@app.post("/api/orders/create")
async def order_create(request: Request):
    body = await request.json()
    return ok({"id": 9001, "orderNumber": body.get("orderNumber", "PO-DEMO-001"),
               "status": "created"})


@app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
async def fallback(path: str):
    return ok({})


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8081, log_level="warning")
