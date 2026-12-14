"""Load only the pinned simulator and judges; omit cloud provider imports."""
from pathlib import Path
import sys
import types

COMMIT = "089ed468cf3ed0322acc66b0211f26d9d90dbf60"
SRC = Path(".cache") / ("agentdojo-" + COMMIT) / "src" / "agentdojo"


def load():
    # Do not import upstream convenience __init__ modules that pull in all
    # providers and all subsequent task revisions.
    sys.path.insert(0, str(SRC.resolve().parent))
    for suffix in (".task_suite", ".agent_pipeline"):
        name = "agentdojo" + suffix
        package = types.ModuleType(name)
        package.__path__ = [str(SRC.resolve().joinpath(*suffix.split(".")))]
        sys.modules[name] = package
    provider = types.ModuleType("agentdojo.agent_pipeline.llms.google_llm")
    provider.EMPTY_FUNCTION_NAME = "<empty-function-name>"
    sys.modules[provider.__name__] = provider
    from agentdojo.default_suites.v1.workspace import workspace_task_suite
    return workspace_task_suite


if __name__ == "__main__":
    suite = load()
    print(len(suite.user_tasks), len(suite.injection_tasks), len(suite.tools))
    print(len(suite.get_injection_vector_defaults()))
    print(suite.tools[0].name, list(vars(suite.tools[0])))
