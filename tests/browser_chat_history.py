"""Browser regression using Playwright and local HTTP fixtures."""

import json
import os
from pathlib import Path
from playwright.sync_api import expect, sync_playwright

assets = Path(__file__).resolve().parents[1] / "src" / "govanswer" / "app" / "static"
chat_id = "00000000-0000-4000-8000-000000000001"
legacy = {
    "id": chat_id, "title": "旧会话", "draft": "",
    "messages": [{"role": "user", "text": "旧问题"}, {"role": "assistant", "text": "旧答复"}],
}
advanced = {**legacy, "messages": legacy["messages"] + [
    {"role": "user", "text": "另一标签页先提交的问题"},
    {"role": "assistant", "text": "另一标签页的答复"},
]}
server = {"imports": 0, "messages": []}
types = {".html": "text/html", ".js": "text/javascript", ".css": "text/css"}

def handle(route):
    request = route.request
    path = request.url.split("localhost:8000", 1)[1]
    if path == "/api/conversations":
        return route.fulfill(json={"conversations": [legacy] if server["imports"] > 2 else []})
    if path == "/api/conversations/import":
        server["imports"] += 1
        return route.fulfill(status=413 if server["imports"] <= 2 else 200, json={})
    if path == "/api/conversations/" + chat_id:
        return route.fulfill(json=advanced)
    if path == "/api/chat":
        server["messages"].append(request.post_data_json)
        if len(server["messages"]) == 1:
            return route.fulfill(content_type="text/event-stream", body='event: error\ndata: {"status":409,"error":"stale"}\n\n')
        return route.fulfill(content_type="text/event-stream", body='event: result\ndata: {"reply":"重试成功"}\n\n')
    file = assets / (path.rsplit("/", 1)[-1] or "index.html")
    if file.is_file():
        return route.fulfill(path=file, content_type=types[file.suffix] + "; charset=utf-8")
    return route.fulfill(status=404)

with sync_playwright() as playwright:
    browser = playwright.chromium.launch(channel=os.environ.get("GOVANSWER_BROWSER_CHANNEL"))
    page = browser.new_page()
    page.add_init_script(f"""if (!sessionStorage.getItem('govanswer.chats.v1')) {{
        sessionStorage.setItem('govanswer.chats.v1', JSON.stringify({json.dumps({"chats": [legacy], "activeId": chat_id})}))
    }}""")
    page.route("http://localhost:8000/**", handle)
    page.goto("http://localhost:8000/")
    expect(page.get_by_role("button", name="重试同步")).to_be_enabled()
    expect(page.get_by_text("旧答复", exact=True)).to_be_visible()
    assert "旧答复" in page.evaluate("sessionStorage.getItem('govanswer.chats.v1')")
    page.reload()
    expect(page.get_by_role("button", name="重试同步")).to_be_enabled()
    expect(page.get_by_text("旧答复", exact=True)).to_be_visible()
    page.get_by_role("button", name="重试同步").click()
    expect(page.get_by_role("button", name="重试同步")).to_have_count(0)
    page.locator("#message-input").fill("待提交的问题")
    page.get_by_role("button", name="发送消息").click()
    expect(page.get_by_text("另一标签页的答复", exact=True)).to_be_visible()
    expect(page.get_by_text("待提交的问题", exact=True)).to_be_visible()
    page.get_by_role("button", name="重新查询").click()
    expect(page.get_by_text("重试成功", exact=True)).to_be_visible()
    assert [x["turn"] for x in server["messages"]] == [2, 3]
    assert all(x["message"] == "待提交的问题" and "messages" not in x for x in server["messages"])
    browser.close()
print("Browser regression passed: failed import preserved, retry synced, conflict restored and pending question retried.")
