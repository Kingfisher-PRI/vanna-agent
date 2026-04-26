from agent.core import create_agent
from config.settings import get_settings
from vanna.servers.fastapi.app import VannaFastAPIServer


def run_web() -> None:
    """Run FastAPI web server with built-in UI."""
    settings = get_settings()

    print("Initializing agent...")
    agent = create_agent()

    server = VannaFastAPIServer(agent, config={"cors": {"enabled": True}})
    print(f"Starting web server on http://{settings.web_host}:{settings.web_port}")
    server.run(host=settings.web_host, port=settings.web_port)
