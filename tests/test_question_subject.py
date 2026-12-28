"""新商品问题检索不得依赖演练名称或数量表达。"""
from app.harness_catalog import topic


def test_product_question_topic() -> None:
    """无参数，验证多意图问句保留本品以外的商品名与实际主题，无返回，匹配错误抛断言异常。"""
    title = "城市展馆通行证"
    prompt = topic("城市展馆通行证包含几份入馆材料？", title)
    assert prompt and prompt == topic("告诉我有几份入馆材料", title)
    assert prompt != topic("告诉我有几张停车券", title)
    assert prompt != topic("城际列车通行证有几份入馆材料", title)
    assert topic("远行服务包", title)
