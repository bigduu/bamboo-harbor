# Bamboo on Harbor

Run the [Bamboo](https://github.com/bigduu/Bamboo-agent) ACP server as a
[Hosted Harbor custom agent](https://docs.harborframework.com/hosted-harbor/custom-agents).
This repository contains the launcher and benchmark examples. Bamboo releases
are built in the upstream repository.

## Try one Terminal-Bench 2.1 task

1. In [Harbor Hub](https://hub.harborframework.com/), configure the inference
   credential for your model. Keep secrets out of job files and Git.
2. Use [the single-task request](examples/tb21.json) with the hosted jobs API.
   Replace the model placeholder and choose the corresponding stored secret.
   The example selects `terminal-bench/fix-git` at dataset revision 6.
   Set `source.ref` to a full commit SHA to pin the launcher.
3. Keep `dry_run` enabled for validation. Check the resolved task count and
   credentials before starting a billable job. A successful preview only
   validates the request.
4. For a live job, set `dry_run` to false and use a new idempotency key.
   Inspect the trial status and verifier reward separately. An infrastructure
   error with no reward is unscored.

Harbor starts the locked Python 3.12 project. The launcher uses HTTPS to fetch
the pinned Linux x86_64 or aarch64 release, verifies the executable's SHA-256,
and starts `bamboo acp` over stdio in auto permission mode with high reasoning
effort. Use disposable sandboxes. The source commit selects the launcher.
The version in [the manifest](harbor-agent.json) selects the Bamboo binary.

## Inference

The launcher reads `ACP_RUNNER_REQUESTED_MODEL` or `BAMBOO_OPENAI_MODEL`.
Hosted jobs use `HOSTED_INFERENCE_TOKEN` with the optional
`HOSTED_INFERENCE_URL`. Provider-qualified models outside `openai/` require
an OpenAI-compatible gateway. For [relay inference](https://docs.harborframework.com/hosted-harbor/relay-inference)
use the Harbor SDK and a connector restricted to the intended provider and model.
A hosted sandbox cannot reach a laptop's loopback address.

For a standalone ACP environment, configure `BAMBOO_OPENAI_API_KEY` and
`BAMBOO_OPENAI_BASE_URL` instead. Do not mix local and hosted credentials.

## Maintenance

Change the manifest version and both executable digests together.
Run `python3.12 -B -m unittest discover` and `uv lock --check` to check
the launcher without making model requests.

## Check installation on a hosted Linux runner

Manually dispatch [Harbor installation](.github/workflows/harbor.yml) on
`main` to stage the exact public commit in a disposable Docker sandbox
for the example task with Harbor CLI 0.28.0. This checks the CLI's source
installation path and uses a constraint for the ACP runner dependency.
It does not call a model, run the verifier, or test Hosted Harbor credentials.
The separate push check starts the binary and exercises the ACP handshake.

## Run a single scored task

The manual **Harbor fix-git** workflow runs Harbor CLI on GitHub-hosted Linux.
It requires a temporary `BAMBOO_TRIAL` Actions secret containing base64-encoded
JSON with `url` (HTTPS OpenAI-compatible API base), `token` (short-lived
inference token), `model` and `commit` (full main SHA). Base64 is only an
encoding. Never put this value in Git, workflow inputs or logs. Use a restricted
token since code inside the task sandbox can access the agent environment.
Remove the secret and revoke access after the run.

The workflow allows one attempt on the pinned task and discards raw logs,
configuration and trajectories. Check the verifier reward in the step log.
A completed trial with reward 0 is a valid failing score.

## Terminal-Bench 4.1.0 on GitHub-hosted Linux

The manual **Harbor TB4.1** workflow accepts a JSON array of unique names
from [the CPU selection](examples/tb41-tasks.json). Each matrix job checks out
one task at the upstream v4.1.0 commit and runs one Harbor 0.28.0 trial with
the matching adapter commit. There are 62 selected tasks out of 66. This
selection omits three H100 tasks and one gene-targeting task.

Use a fresh, short-lived relay secret for each dispatch. The Actions secret
`BAMBOO_TB41` uses the same encoding and fields as the single-task workflow
plus `tasks` (the selected names) and optional `check_relay` (boolean). The
runner derives the bearer token as a lowercase hex HMAC-SHA256 of
`task:<task-name>` using the secret's token as a UTF-8 key. Only that
task's token enters its sandbox. When relay checks are enabled, an unauthenticated
POST with a random 48-character lowercase hex `X-Relay-Check` must return
401 with the hex HMAC-SHA256 of that challenge in `X-Relay-Proof`. Reject
all other challenge formats. Restrict the relay to one model and revoke
each task token when its job finishes. Never give the runner a provider key.

The separate verifier uses the task's original tests. A small
[Docker adapter](examples/docker_verifier.py) secures the verifier's root-owned
log directory before grading to address [Harbor #4469](https://github.com/harbor-framework/harbor/issues/4469).
The final `TB41_RESULT` line reports a reward only when Harbor marks it valid.
Check for missing results and agent errors before aggregating. Logs and
trajectories remain on the disposable runner.

This workflow is for development evaluation. Hosted runners stop after six
hours, below the task suite's eight-hour agent budget. If a task requests
more cores than the runner provides, Docker uses the available host cores.
Track these constraints when comparing results.

### Optional resumable transport and private diagnostics

Set `resume_sse` to true only with a compatible relay. The runner authenticates
the primary URL and any `alternatives` using the challenge above. It binds a
task-token-protected proxy on the local Docker bridge. On an interrupted SSE
stream it repeats the same payload with the same random 32-hex `X-Stream-Id`
and a decimal `X-Stream-Offset` counting uncompressed bytes already forwarded.
Relays must share one generation cache, scope IDs to the task, check payload
identity, echo the offset, and replay from that position. Return 410 for expired
streams and 409 for mismatches. Upstream failures must not synthesize a DONE
event. Only an explicit SSE DONE marker completes the response.

For diagnostics supply a new base64-encoded 32-byte `diagnostic_key` per
dispatch inside the Actions secret. Keep a private copy until retrieval.
The runner emits a `TB41_DIAGNOSTIC` line for each trial including valid rewards.
Decode its base64 value, then use AES-256-GCM with the first 12 bytes as nonce,
the remaining ciphertext and tag, and UTF-8 `<commit>:<task>` as associated data.
Only redacted diagnostics and transport counters are encrypted. Raw transcripts
and provider credentials are never uploaded. The key stays outside the sandbox.
Install `cryptography==48.0.1` for the workflow tests.

For temporary Cloudflare URLs only, a system name lookup failure triggers a
second lookup via Cloudflare DNS over HTTPS. The runner accepts public A records
for the original name only and retains TLS hostname checks and the relay proof.

For relays that buffer a complete generation before delivering it, set
`buffered_sse` in the temporary TB4.1 settings. This raises the first semantic
event deadline from 600 to 7200 seconds in the disposable Bamboo data directory.
Keepalive comments still need to arrive during generation. The normal streaming
watchdog, verifier and total task budget are unchanged.
