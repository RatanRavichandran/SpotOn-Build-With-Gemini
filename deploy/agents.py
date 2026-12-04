"""Deploy a Spot On ADK agent and print its full Agent Engine resource name."""
import argparse
import os
import sys
from importlib import import_module
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config.settings import settings


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--agent", choices=("after_call", "call_analyst"), required=True)
    parser.add_argument("--location", default=settings.location, help="Agent Engine runtime region")
    parser.add_argument("--staging-bucket", default=os.getenv("AGENT_STAGING_BUCKET"), help="gs:// staging bucket")
    parser.add_argument("--service-account", default=os.getenv("AGENT_SERVICE_ACCOUNT"))
    args = parser.parse_args()
    if not settings.project or not args.staging_bucket or not args.staging_bucket.startswith("gs://"):
        parser.error("set GOOGLE_CLOUD_PROJECT and AGENT_STAGING_BUCKET (or --staging-bucket gs://...)")
    try:
        agent_module = import_module(f"agents.{args.agent}.agent")
    except ModuleNotFoundError as error:
        if error.name == f"agents.{args.agent}":
            parser.error(f"{args.agent} has not been implemented")
        raise

    from vertexai import Client, init
    from vertexai.agent_engines import AdkApp

    config = {
        "display_name": f"Spot On {args.agent.replace('_', ' ').title()}",
        "staging_bucket": args.staging_bucket,
        "requirements": [
            f"google-cloud-aiplatform[agent_engines,adk]=={version('google-cloud-aiplatform')}",
            f"google-adk=={version('google-adk')}",
            f"cloudpickle=={version('cloudpickle')}",
            "google-cloud-firestore", "pydantic-settings",
        ],
        "extra_packages": ["agents", "backend", "config"],
        "env_vars": {"CHECK_MODEL": settings.check_model, "CHECK_LOCATION": settings.check_location,
                     "GOOGLE_GENAI_USE_VERTEXAI": "true"},
    }
    if args.service_account:
        config["service_account"] = args.service_account
    os.chdir(ROOT)
    init(project=settings.project, location=args.location)
    client = Client(project=settings.project, location=args.location)
    deployed = client.agent_engines.create(agent=AdkApp(agent=agent_module.root_agent), config=config)
    print(deployed.api_resource.name)


if __name__ == "__main__":
    main()
