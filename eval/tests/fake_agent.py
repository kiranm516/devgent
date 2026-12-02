"""A scripted stand-in for the agent CLI, so the harness can be tested against the real kit flow.
It is started the way `agent_cmd` starts Copilot: the prompt is the only argument, the case
repository is the working directory, and DEVGENT_ROLE names the agent (none for the judge)."""
import glob
import json
import os
import subprocess
import sys

PLAN = """---
ticket: {key}
tier: T1
plan_version: 1
---
# Plan: {key}

## Problem and outcome
Reject orders without a customer id.

## Triage
Proposed tier: T1

## Requirements
- R-01: A request without a customer id is rejected with 400.

## Scenarios and API contract
| ID | Class | Scenario | Covers | Expected result |
| --- | --- | --- | --- | --- |
| SC-01 | validation | Missing customer id | R-01 | 400 |

## Design
Current flow, proposed flow.

### Change map
| File | Change | Reason |
| --- | --- | --- |
| src/main/java/app/OrderService.java | validate | R-01 |

## Test matrix
| Scenario | Level | Test |
| --- | --- | --- |
| SC-01 | Unit | OrderServiceAgentTest.rejectsMissingCustomer |

## Slices
### S-01: validation
- Covers: R-01, SC-01
- Paths: `src/main/java/app/OrderService.java`, `src/test/java/app/**`
- Exit check: `./gradlew test` passes

## Decision list
### D-01: Reject or default?
- Why a human: changes what clients see
- A: Default to the guest customer.
- B: Reject with 400.
- Recommendation: B, because no caller omits the id today
- Reversible: yes
- Answer:
"""
REVIEW = """# Review: {key}

## Plan objections

| ID | Objection | Disposition | Reason or owner |
| --- | --- | --- | --- |
| O-01 | No timeout scenario | | |

## Diff findings
"""
ROUND = """
### Round {n}

Reviewed head: `{head}`

| ID | Severity | File:line | Failure scenario | Recommended fix | Type | Action | Status |
| --- | --- | --- | --- | --- | --- | --- | --- |
| F-01 | minor | src/main/java/app/OrderService.java:1 | null id | guard it | defect | fix | {status} |
"""
SERVICE = "src/main/java/app/OrderService.java"


def sh(*args):
    return subprocess.run(list(args), check=True, stdout=subprocess.PIPE, universal_newlines=True).stdout.strip()


def commit(message):
    sh("git", "add", "-A", "--", "src", "docs")
    sh("git", "commit", "-q", "-m", message)


def main(prompt):
    role = os.environ.get("DEVGENT_ROLE")
    if role is None:  # the judge: both changes meet the one criterion
        marks = {"criterion": "Reject a missing customer id", "change_1": "met", "evidence_1": SERVICE}
        reply = {"criteria": [marks], "extra_1": "none", "summary": "Both do it."}
        if os.path.exists("change-2.diff"):
            marks.update(change_2="met", evidence_2=SERVICE)
            reply["extra_2"] = "none"
        print("Here is my grading.\n" + json.dumps(reply))
        return
    if role == "scout":
        print("Proposed tier: T1 (path floor: T0)\nObserved\n- validation is missing — %s:1" % SERVICE)
        return
    folder = [f for f in glob.glob("docs/agent-work/*") if not os.path.basename(f).startswith("_")][0]
    key = os.path.basename(folder)
    if role == "architect":
        text = PLAN.format(key=key)
        if "revise" in prompt:
            text = text.replace("customer id.\n\n## Triage", "customer id. Timeouts are out of scope.\n\n## Triage")
        with open(os.path.join(folder, "plan.md"), "w") as fh:
            fh.write(text)
    elif role == "reviewer" and "challenge" in prompt:
        with open(os.path.join(folder, "review.md"), "w") as fh:
            fh.write(REVIEW.format(key=key))
    elif role == "reviewer":
        again = "review the fixes" in prompt
        path = os.path.join(folder, "review.md")
        with open(path) as fh:
            text = fh.read().split("\n## Review brief")[0]
        with open(path, "w") as fh:
            fh.write(text + ROUND.format(n=2 if again else 1, head=sh("git", "rev-parse", "HEAD"),
                                         status="fixed" if again else "open"))
            fh.write("\n## Review brief\n\n- Open findings: %s\n" % ("none" if again else "F-01"))
        commit("%s: review round" % key)
    elif role == "implementer":
        fixing = "fix the findings" in prompt
        with open(SERVICE, "w") as fh:
            fh.write("class OrderService { void validate() {%s} }\n" % (" /* guarded */ " if fixing else ""))
        os.makedirs("src/test/java/app", exist_ok=True)
        with open("src/test/java/app/OrderServiceAgentTest.java", "w") as fh:
            fh.write("class OrderServiceAgentTest {}\n")
        commit("%s: validate the customer id\n\nSlice: S-01\nAI-Codegen: true" % key)
        print(sh("./devgent", "slice", "review", "S-01", "-m", "built; ./gradlew test passes"))


if __name__ == "__main__":
    main(sys.argv[1])
