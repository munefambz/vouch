"""Chat titles are generated from the first exchange."""


def test_auto_title_from_first_exchange():
    from vouch.ai.assistant import _auto_title

    class FakeClient:
        def chat(self, messages, **kwargs):
            assert kwargs.get("operation") == "assistant_title"
            return {"content": '"Best Fit Opportunities"'}

    title = _auto_title(FakeClient(), "Which opportunities best fit my business?",
                        "Here are the closest matches…", user_id=1, business_id=1)
    assert title == "Best Fit Opportunities"


def test_get_client_refreshes_cached_key(app):
    import vouch.ai.client as client

    with app.app_context():
        original_key = app.config.get("CAIMEX_API_KEY", "")
        try:
            app.config["CAIMEX_API_KEY"] = ""
            client._client = client.CaimexClient(app)
            app.config["CAIMEX_API_KEY"] = "sk-test-key"
            got = client.get_client()
            assert got.api_key == "sk-test-key"
            assert got._headers()["Authorization"] == "Bearer sk-test-key"
        finally:
            app.config["CAIMEX_API_KEY"] = original_key
            client._client = None


def test_auto_title_failure_is_safe():
    from vouch.ai.assistant import _auto_title

    class BrokenClient:
        def chat(self, messages, **kwargs):
            raise RuntimeError("offline")

    assert _auto_title(BrokenClient(), "hello", "hi", user_id=1, business_id=1) is None
