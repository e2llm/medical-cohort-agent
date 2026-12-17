"""Talk to a demo agent using one Kibana conversation for the session."""
import argparse
from getpass import getpass

from agent.setup import AGENT_ID, SetupError
from scripts.stack import Stack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", help="Presenter username (otherwise use the configured account)")
    parser.add_argument("--fleet", action="store_true", help="Use the Fleet Maintenance agent")
    args = parser.parse_args()
    stack = Stack()
    if args.username:
        stack.kb_auth = (args.username, getpass("Presenter password: "))
    agent = "fleet-maintenance" if args.fleet else AGENT_ID
    conversation_id = None
    print(f"Connected to {agent}. Type /quit to end the session or /new for a fresh conversation.")
    while True:
        try:
            line = input("\nYou > ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if line == "/quit":
            break
        if line == "/new":
            conversation_id = None
            continue
        if line:
            reply = stack.converse(line, agent_id=agent, conversation_id=conversation_id)
            conversation_id = reply.get("conversation_id", conversation_id)
            print(reply.get("response", {}).get("message") or "No text returned. Inspect the run in Kibana.")


if __name__ == "__main__":
    try:
        main()
    except SetupError as exc:
        raise SystemExit(str(exc)) from None
