import sys
import asyncio


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "cli"

    if mode == "cli":
        from cli.app import run_cli

        asyncio.run(run_cli())
    elif mode == "web":
        from web.app import run_web

        run_web()
    elif mode == "chainlit":
        from chainlit_app import run_chainlit

        run_chainlit()
    elif mode == "feishu":
        from feishu.bot import run_feishu

        asyncio.run(run_feishu())
    elif mode == "train":
        from training.train import run_training

        asyncio.run(run_training())
    elif mode == "eval":
        from eval import run_eval

        asyncio.run(run_eval())
    else:
        print(f"Unknown mode: {mode}")
        print("Usage: python main.py [cli|web|chainlit|feishu|train|eval]")
        sys.exit(1)


if __name__ == "__main__":
    main()
