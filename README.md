# U1AI

**Engineering workspace for accessibility, edge intelligence, and accountable AI.**

[Portfolio](https://github.com/Unmute1-Ai/Unmute1ai#readme) · [Engineering](https://github.com/Unmute1-Ai/U1Ai#readme) · [Security evidence](https://github.com/Unmute1-Ai/glass-box#readme)

U1AI connects the Unmute1AI architecture with its reference implementations. The current checked-in build track is **AEGIS-Q v0.1**, an embodied security scaffold for wearable, robotic, and multimodal sensing use cases.

## Visual walkthrough

![AEGIS-Q v0.1 reference demo landing page](docs/walkthrough/01-aegis-q-overview.png)
AEGIS-Q v0.1 browser demo (`aegis-q/v0.1/index.html`): the landing page for the current build track.

![AEGIS-Q security-state demo returning SPOOFED_SENSOR](docs/walkthrough/02-aegis-q-security-state.png)
Setting sensor provenance to "Unverified" and pressing "Evaluate locally" returns `SPOOFED_SENSOR` with an advisory quarantine proposal and no device authority.

![AEGIS-Q pytest run and scripts/demo.py output](docs/walkthrough/03-aegis-q-python-demo.png)
Terminal output: the AEGIS-Q test suite (22 passed) and `python scripts/demo.py`, which shows a NORMAL security state, a SHA3 device commitment, and the NVIDIA runtime contract reported as not admitted.

![u1-companion gate demo with verified receipt chain](docs/walkthrough/04-u1-companion-gate-demo.png)
Terminal output: u1-companion v0.1 tests (100 passed) and `python scripts/demo.py`, which routes six envelopes through the pre-effect gate (consent denial, advisory refusal, local failover) and then verifies the hash-chained receipts.

![U1 CLI tenant init and doctor --strict onboarding gate](docs/walkthrough/05-u1-cli-tenant-doctor.png)
Terminal output: `u1 tenant init` scaffolds a tenant, `u1 doctor --strict` exits 1 on its empty corpus, and the built-in `staff` tenant passes with a seeded one-file corpus against a local Ollama endpoint.

![U1 eval harness offline run with per-scenario verdicts](docs/walkthrough/06-u1-eval-harness-run.png)
Terminal output: `python -m u1_eval run` runs 17 scenarios offline through the gated agent loop with a scripted model. The one `fail` and one `error` are the deliberately failing fixtures.

![U1 Call practice mode with approved request and transcript](docs/walkthrough/07-u1-call-practice.png)
U1 Call (`u1-call/index.html`) in practice mode: the request is reviewed and explicitly approved, then the transcript plays in the page. No phone call is placed; live calling needs a telephony provider that is not connected.

![U1 Evidence Gate blocking a 92% confidence claim with missing provenance](docs/walkthrough/08-evidence-gate-blocked.png)
U1 Evidence Gate (`artifacts/u1-evidence-gate/`): with `Provenance: missing`, a 92% confidence claim is BLOCKED, because confidence alone cannot grant authority.

![U1 Call on a 390px mobile viewport](docs/walkthrough/09-mobile-u1-call.png)
U1 Call on a 390x844 mobile viewport.

Captured on 2026-12-28 with headless Microsoft Edge (Playwright) at 1280x800, and 390x844 for the mobile view. The static pages were served locally from the repository. The terminal screens are real command output from Python 3.12 after editable installs (`uv pip install -e`) of `aegis-q/v0.1`, `u1-companion/v0.1`, `cli`, and `evalharness`, rendered as HTML and then screenshotted. Commands: `python -m pytest -q`, `python scripts/demo.py`, `u1 tenant init` / `u1 doctor --strict`, and `python -m u1_eval run --scenarios evalharness/scenarios --out-dir eval-run`.

## Start here

| Goal | Resource |
| --- | --- |
| Install the Ubuntu desktop foundation | [Unmute1AI OS 0.1](unmute1ai-os/) |
| Understand the portfolio | [Unmute1AI project directory](https://github.com/Unmute1-Ai/Unmute1ai#readme) |
| Explore the reference implementation | [AEGIS-Q v0.1](aegis-q/v0.1/) |
| Run the reference demo | [AEGIS-Q setup](aegis-q/v0.1/README.md) |
| Review the governed provider adapter layer | [u1-companion v0.1](u1-companion/v0.1/) |
| Review release requirements | [Production readiness](PRODUCTION_READINESS.md) |
| Review safeguard requirements | [Preparedness and quantum safeguards](Sentinel-Preparedness-and-Quantum-Safeguards.md) |
| Inspect evaluation evidence | [Glass Box](https://github.com/Unmute1-Ai/glass-box) |

## AEGIS-Q status

The v0.1 source is present on the default branch. It produces advisory security states and action proposals. The reference build excludes real physical actuation, financial transactions, health-system writes, destructive actions, and official emergency alerts.

NVIDIA, TensorRT, CUDA, Jetson, and cuPQC interfaces are integration targets or contracts; this scaffold does not demonstrate those runtimes or a deployed post-quantum security system.

## u1-companion status

The v0.1 provider adapter layer ([u1-companion/v0.1](u1-companion/v0.1/)) is present on the default branch. It routes content-class envelopes through a deterministic pre-effect gate (shape, class, tier, egress, consent, cost), issues signed consent grants, and records every decision as a hash-chained receipt consumed before any effect. Providers are integrations, never authorities: a provider's availability, pricing, or content policy can reroute a request (ultimately to the local path), never change what a user may express.

Every adapter in this build is a stub or deterministic mock — no live vendor integration exists, and the essential text-first path runs with zero external providers configured.

## U1 CLI tenants

The terminal agent ([cli/](cli/)) scopes sessions by tenant: the built-in `staff` tenant is the default (`u1 --tenant staff`), profiles live at `~/.config/u1/tenants/<name>.json`, and the `--tenant` flag or `U1_TENANT` environment variable selects one. `u1 tenant init` scaffolds a profile fail-closed, and `u1 doctor --strict` gates onboarding on a non-empty corpus — see the [U1 CLI README](cli/README.md). Tenancy is configuration and receipt attribution, not an authentication or isolation boundary.

## Design principle

> Model capability can change. Principal authority does not.

Perception and reasoning can propose actions. A separately enforced authorization boundary must decide whether an action may execute. Model confidence and evaluator scores do not grant permissions.

## Contributing

Identify the component and the behavior you want to improve. Include reproduction steps for bugs and evidence for changes to security or performance claims. Consult the subproject's setup and readiness documentation before proposing deployment.

---

**Unmute1AI · Making every signal accessible to all.**
