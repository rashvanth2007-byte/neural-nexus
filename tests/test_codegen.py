from core import codegen, config


def test_refusal_text_is_exact_jury_string():
    assert config.NOT_FOUND == "NOT FOUND IN PROVIDED DATASHEET"


def test_wants_code():
    assert codegen.wants_code("Generate a Verilog localparam block for TIM1_CR1") == "verilog"
    assert codegen.wants_code("give me the #define header for USART_CR1") == "c"
    assert codegen.wants_code("Generate C header for the ADC control register") == "c"
    assert codegen.wants_code("What is the supply voltage of LM358?") is None
    assert codegen.wants_code("List the electrical parameters") is None


def test_retrieval_query_drops_format_words():
    assert codegen.retrieval_query("Generate a ready-to-paste C #define header for USART_CR1 register") == "USART_CR1 register"
    assert codegen.retrieval_query("Verilog localparam block for CAN_FD_TURBO_EN in TIM2?") == "CAN_FD_TURBO_EN TIM2"


def test_ui_files_are_never_served_stale():
    from fastapi.testclient import TestClient
    import server
    c = TestClient(server.app)
    for path in ("/", "/app.js", "/app.css"):
        assert c.get(path).headers.get("cache-control") == "no-cache", path
