# Hackathon demo guide

## Before presenting

Install the prerequisites and run the [quick start](../README.md#quick-start). Use the default local runner for a demo without a container daemon or model credentials. Set `FAULTLENS_DB` to a new file path before launching to start with an empty incident history. Each trigger creates its own checkout deployment, so there is no manual reset between incidents.

Open [FaultLens](http://127.0.0.1:3000) and select **Open workspace**. Check for **API connected** and **Checkout lab**. The [direct workspace link](http://127.0.0.1:3000/#workspace) skips the introduction. If the browser remembers a previous workspace, select **Connections → HTTP** and save `http://127.0.0.1:8000/api/v1`. The [health endpoint](http://127.0.0.1:8000/api/v1/health) identifies the runner and whether model credentials were configured.

## Live walkthrough

1. Select **Duplicate charge**. Keep **Investigate automatically** enabled and click **Trigger failure**. Two retries with the same checkout key should reuse one ledger entry. The broken deployment creates two.
2. Show the incident ID and the pinned Git revision. Open **Activity** for the six steps. Each step records its own outcome.
3. On **Evidence**, expand the Payment logs and deployed code change. Compare the two charge IDs and explain why adding the ledger size to a key makes a retry look new.
4. Open **Trace waterfall**. The Order request calls User once and Payment twice. The horizontal positions come from measured HTTP spans.
5. In **Patch & verification**, show the original HTTP 409, the corrected HTTP 200 and the five regression outcomes. The proposed diff removes the changing suffix. Download the diff or export the JSON report.
6. Select **Review & approve**, enter a review note, acknowledge the evidence and record the decision. Reload to show persistence. Approval closes this lab incident. It leaves the source repository and any deployment untouched.
7. Try **Payment timeout** or **Schema mismatch**. Clear **Investigate automatically** to demonstrate manual triage. Reject a patch to leave the incident open for another run.

## What the judges can verify

| Evidence | How to check it |
| --- | --- |
| Real HTTP traffic | Read the service handlers and trace capture in [exercise.py](../services/demo/exercise.py). |
| Reproducible change | Compare the deployment diff in Evidence with the proposed reverse change. Each run recreates the fixture Git history and checks its SHA. |
| Execution | Inspect the command IDs, exit codes, timings and gate output. The optional Docker mode uses a local image ID. |
| Review integrity | The server rejects a replaced patch, a duplicate decision or an approval with missing or failed gates. See [integration tests](../services/tests/test_api.py). |
| Honest scope | Three controlled checkout regressions, an in-memory payment ledger and a local workspace. The report states whether a model or the local repair rule supplied the change. |

## Troubleshooting

- If port 3000 or 8000 is occupied, stop the previous local demo before launching a new one.
- A changed fixture revision after a code update requires a new trigger. An existing incident stays pinned to the original deployment.
- If Docker mode fails to initialize, pull the documented image and verify the local daemon can mount temporary directories. The local runner is available with `FAULTLENS_RUNNER=local`.
- Run the browser suite with the dashboard stopped. Playwright starts a separate instance with an empty temporary database.
