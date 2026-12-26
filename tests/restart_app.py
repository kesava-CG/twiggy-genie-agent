"""Start one application process for the process-restart verification."""

import os

import uvicorn

from backend.app.genie.fake_llm import FakeLlmProvider
from backend.app.genie.llm_tools import ToolProposal
from backend.app.main import create_app


def main() -> None:
    app = create_app()
    if os.environ.get("RESTART_FAKE_MODE") == "add":
        app.state.genie_llm = FakeLlmProvider(
            turns=[
                (
                    ToolProposal(
                        name="add_to_cart",
                        arguments={"dish_id": "D0001", "quantity": 1},
                        call_id="add",
                    ),
                ),
                "Added the dosa.",
            ]
        )
    else:
        app.state.genie_llm = FakeLlmProvider(replies=["Fake Genie reply"])
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=int(os.environ["RESTART_PORT"]),
        workers=1,
        log_level="warning",
    )


if __name__ == "__main__":
    main()
