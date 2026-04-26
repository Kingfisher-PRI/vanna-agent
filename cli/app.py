import asyncio
import uuid

from agent.core import create_agent, make_request_context


async def run_cli() -> None:
    """Run interactive CLI mode."""
    print("Initializing agent...")
    agent = create_agent()
    print("Agent ready. Type your question (or /quit to exit).\n")

    conversation_id = str(uuid.uuid4())

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            print("\nGoodbye!")
            break

        if not user_input:
            continue
        if user_input == "/quit":
            print("Goodbye!")
            break
        if user_input == "/new":
            conversation_id = str(uuid.uuid4())
            print("New conversation started.\n")
            continue

        context = make_request_context(cli_mode=True)
        print()

        try:
            async for component in agent.send_message(
                request_context=context,
                message=user_input,
                conversation_id=conversation_id,
            ):
                # Extract text from UiComponent
                simple = getattr(component, "simple_component", None)
                if simple and hasattr(simple, "text") and simple.text:
                    print(f"Assistant: {simple.text}")
                    continue

                rich = getattr(component, "rich_component", None)
                if rich and hasattr(rich, "content") and rich.content:
                    print(f"Assistant: {rich.content}")
                    continue

                # Fallback: try direct attributes
                text = getattr(component, "text", None)
                if text:
                    print(f"Assistant: {text}")
        except Exception as e:
            print(f"Error: {e}")

        print()
