"""录制离线工具运行时的一次多工具协作，回看执行观察、引用与历史记录。"""

from collections.abc import Callable
from unicodedata import normalize

from playwright.sync_api import Page, expect


def run(page: Page, shot: Callable[[str], None]) -> None:
    """接收已登录的 Page 和截图回调 shot(str)，完成演示后返回 None。

    超时抛 Playwright TimeoutError，非离线模式、引用缺失或历史不符抛 AssertionError，
    截图回调异常原样传递。
    """
    expect(page.get_by_role("heading", name="运行调试")).to_be_visible()
    # 只有明确显示离线模式才发起演示，防止调用外部收费模型。
    expect(page.locator("header").get_by_text("离线模式", exact=True)).to_be_visible()
    expect(page.get_by_role("heading", name="最近运行")).to_be_visible()
    page.wait_for_timeout(750)
    # 联动工作台不会把任何店铺商品预设成演练商品，主动选择本次已授权的验收 SKU。
    page.get_by_label("商品编码").fill("TRAVEL-01")
    page.get_by_label("咨询问题").press_sequentially("指南有几份，能看图片和讲解视频吗，今天多少钱？", delay=50)
    message = page.get_by_label("咨询问题").input_value()
    assert "指南" in message and "视频" in message
    page.wait_for_timeout(1_450)
    shot("overview")

    with page.expect_response("**/api/runs") as submitted:
        page.get_by_role("button", name="开始运行").click()
    assert submitted.value.ok, "未能创建运行记录"
    run_id = submitted.value.json()["id"]
    result = page.locator(".panel.result")
    expect(result.get_by_text("已完成", exact=True)).to_be_visible(timeout=25_000)
    expect(result.get_by_text("已请求独立报价", exact=True)).to_be_visible()
    # 运行完成也可能只有部分证据。图片与视频均需实际召回，才可用于组合问题演示。
    expect(result).not_to_contain_text("暂不可用")
    expect(page.locator(".span-row")).to_have_count(3)
    page.wait_for_timeout(1_200)
    page.locator(".trace-layout").scroll_into_view_if_needed()
    page.wait_for_timeout(900)

    # 对齐用户点击的工具与右侧观察，避免仅展示第一条默认预览。
    second = page.locator(".span-row").nth(1)
    second.click()
    expect(second).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_text("工具参数", exact=True)).to_be_visible()
    page.wait_for_timeout(1_500)
    page.get_by_role("button", name="来源引用").click()
    sources = page.locator(".trace-layout .inset")
    for kind in ("知识", "图片", "视频", "报价引用"):
        expect(sources.get_by_text(kind, exact=True).first).to_be_visible()
    # 等待原图和媒体元数据到达，避免静态证据只有空白占位。标题与瀑布要留在同一视口中。
    expect(sources.locator("img").first).to_have_js_property("complete", True)
    page.wait_for_function("document.querySelector('.trace-layout img')?.naturalWidth > 0 && document.querySelector('.trace-layout video')?.readyState >= 1")
    bounds = page.locator(".trace-layout").bounding_box()
    assert bounds is not None, "执行瀑布不可见"
    page.mouse.wheel(0, bounds["y"] - 140)
    page.wait_for_timeout(850)
    shot("result")
    sources.last.scroll_into_view_if_needed()
    page.wait_for_timeout(950)

    page.get_by_role("button", name="运行记录", exact=True).click()
    page.get_by_label("搜索运行").fill(run_id)
    expect(page.locator("tbody tr")).to_have_count(1)
    page.wait_for_timeout(1_200)
    page.locator("tbody").get_by_role("button").click()
    assert normalize("NFKC", message) in normalize("NFKC", page.locator(".panel.result").inner_text())
    page.get_by_text("请求标识与模型", exact=True).click()
    expect(page.locator(".trace-layout details")).to_contain_text(run_id)
    page.locator(".trace-layout details").scroll_into_view_if_needed()
    page.wait_for_timeout(1_500)
