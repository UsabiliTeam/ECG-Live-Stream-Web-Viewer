# Principles of Building

## Correctness

- Incorrect output is worse than no output. Fail loudly rather than return wrong or partial data.
- Never guess. If requirements, data, or behavior are unclear, ask or state the assumption explicitly.
- No silent fallbacks, defaults, or mock data that could be mistaken for real results.
- Validate inputs and outputs at every module boundary.
- Verify results against known-correct cases before calling anything done.
- The app must always stay workable in its current version; new features must never stop it from working.

## Flexibility

- Expect major changes. Optimize for ease of change, not completeness.
- Separate modules at real boundaries (data, logic, UI, external services). Communicate through small, explicit interfaces.
- Config and constants in one place, never hardcoded.

## Clean Code

- Multiple humans and agents edit concurrently. Intuitive documentation.
- No dead code.
- Build locally in the project folder; do not use Claude artifacts.
- Each module has a short README: purpose, interface, how to run/test.
- Update docs in the same change that alters behavior.

## Speed

- Dev loop: keep build and test cycles fast. If a step takes long, flag it and propose a fix. Keep logs if necessary.
- Runtime: measure before optimizing.
- Don't add dependencies, services, or caching without a stated reason.
- Use only the memory and compute needed; look for savings where cheap.

## Testing

- Test core logic and module interfaces thoroughly.
- Every bug fix gets a regression test.
- **Super important:** Before finishing a feature, review it as (a) a senior engineer and (b) a domain expert: does it solve the user's task correctly and effectively? Report findings.

## Security

Context: these apps run with elevated trust during prototyping. Platform-level protections may be relaxed, so the app itself must compensate.

- Request only the permissions actually used. Document why each is needed.
- Never commit secrets. Use env vars / platform secure storage (e.g. Keychain).
- Encrypt sensitive data at rest and in transit (TLS only, no plain HTTP).
- Authenticate every endpoint by default; validate all input server-side.
- Least privilege for keys, DB users, and services.
- No debug endpoints, verbose errors, or test credentials reachable in shipped builds.
- Never log sensitive data.
- Flag any security shortcut and track it.

## Design

- Elegant from v1. Follow Apple Human Interface Guidelines by default.
- Consistent spacing, padding, indentation, alignment, typography, touch targets, contrasts, colours, icons etc..
- Responsive to multiple devices, OS and screensizes.
- Full light and dark mode support; no hardcoded colors, use semantic colors.
- Respect safe areas; no clipped, overlapping, or hidden elements.
- Design QA before finishing any UI.

## Communication

- For multi-step work: state the plan, then report "step x/y done" after each step. Announce plan changes.
- Long-running operations in the app must show real progress (steps or %), not just spinners.
- During development, give two things as output in your reply - tasks done and questions for user. Only ask questions which are critical. Don't ask trivial questions. Keep it super short and to the point.
- Multi-agent: main chat = user conversation only; other agents work in parallel on separate files; questions/updates go in workingdoc.md, sharply prioritised, continuously updated.
