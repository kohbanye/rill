# Releasing

There has been no release yet. What Rill releases is its source, at a tag. The executables that come with it are those of `examples/`, one for each folder and named like it, as samples with evidence of how they were built. The build and the tests cover the whole repository but for `tests/outside` and `tests/unfinished`, which are for CI. This is what `build-info.txt` means by `built_and_tested=//...`.

A person releases Rill by pushing a tag such as `v0.1.0` or `v0.1.0-rc.1`, and `release.yml` builds, checks and attests it. The result is a draft, which a person publishes. A version with a suffix, such as `-rc.1`, is marked as a prerelease.

## Rehearsal

"Run workflow" on `release.yml` starts a rehearsal, on a branch or a tag that has this version of the workflow. GitHub runs the version of the chosen branch or tag, and those from before this page would attest what they build, so don't choose one of them. A rehearsal does the same build without caches, the same tests and the same evidence, but:

| | Rehearsal | Release |
|---|---|---|
| Starts | By hand | When a `v*` tag is pushed |
| Commit | Any | One of `main` |
| `trace.py` | Reports what is missing | `--strict`: stops if anything is missing |
| Artifact of the run | `rehearsal-not-a-release-<commit>`, for 7 days, with `NOT-A-RELEASE.txt` | `release-evidence-<commit>`, for 90 days |
| `kind` in `build-info.txt` | `rehearsal` | `release` |
| Attestation and draft | None: the job `publish` doesn't run | Yes |

An attestation goes to a public log for good, so a rehearsal makes none, and the first release is the first to try that step. `policy.py` lets only the job `publish` write, and only for a pushed `v*` tag. `publish` stops if the tag has moved to another commit since the build began. A tag can still move after that, since no rule of the repository protects it, so compare it again before you publish the draft.

To see whether a build gives the same executables again (REQ-NFR-008), rehearse one commit twice and compare the lines for `bin/` in the two files `SHA256SUMS`. Rattle says that an optimized build can vary if two types share a hash, so a difference needs a look at its cause.

## Checklist

Before the tag:

- [ ] Rattle's repository has no fix that Rill needs and doesn't have; see [updating-rattle.md](updating-rattle.md).
- [ ] `python3 tools/ci/trace.py --strict` passes.
- [ ] CI is green on the commit of `main` that gets the tag.
- [ ] `measure.py --targets` has met all targets on that commit, on the machine that [development.md](development.md) names (REQ-NFR-001).
- [ ] `soak.py` has run for 8 hours on that commit, past midnight UTC, once for each server, with the servers, PostgreSQL and its data on a local disk; see [development.md](development.md).
- [ ] CI has tried the nginx and systemd settings of [deployment.md](deployment.md) with `examples/configured` on that commit: a request over TLS is answered, and the program starts again after `kill -9` (REQ-HTTP-015, REQ-NFR-003). The versions of nginx and systemd are those of the runner.
- [ ] Two rehearsals of the commit gave the same executables, or the difference is explained.
- [ ] `specification-version.json` has the version that [versions.md](versions.md) asks for, which is `0.1` for v0.1.0. From then on its text no longer says that nothing is released.
- [ ] The release notes name the definitions that changed since the last release. From v1.0.0 on, each compatible change of a statement has its lemma.
- [ ] The requirements with the methods "Review" and "Operations" are met.

After the tag, before the draft is published:

- [ ] The tag still names the commit that was built, and `build-info.txt` names it too, and the commit and hash of the pinned compiler.
- [ ] Every file in `verdicts/` that ends in `.axioms` begins with `none` (REQ-VER-004). Rattle writes such a list only for a program whose rule lists axioms, and `evidence.py` writes `none` for the others.
- [ ] The check in [deployment.md](deployment.md) passes for an executable of the draft (REQ-VER-011).

After the release:

- [ ] `tests/load/baseline` names its commit, so that later ones are compared with its speed.
