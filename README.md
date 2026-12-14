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
