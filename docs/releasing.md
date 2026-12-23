# Releasing

Only the owner decides when there is a release. [All of them](https://github.com/ryakel/harvestarr/releases).

## Commit messages

They follow [Angular's format](https://github.com/angular/angular/blob/main/contributing-docs/commit-message-guidelines.md),
and so do pull request titles. A check refuses anything else.

    type(scope): what it does now

| Type | For | Next version |
|---|---|---|
| `feat` | Something new for users | 0.**x**.0 |
| `fix`, `perf`, `revert` | Something better for users | 0.0.**x** |
| `build`, `ci`, `docs`, `refactor`, `test` | Nothing users notice | None |

The scope is optional. If something stops working as it did, add `!` before the colon, or a
paragraph starting with `BREAKING CHANGE: ` that says what to do. That raises the first number, or the
second one while it is still 0.

Commits from before this was introduced don't follow it. They are all part of v0.1.0.

## Making a release

1. On GitHub: Actions > Release > Run workflow, on `main`. This is a rehearsal: it shows the version
   and its notes, runs every test, including those with real Sonarr, Radarr and Prowlarr, and publishes
   the image to a registry that disappears afterwards.
2. Run it again with Publish ticked. It repeats all that, but pushes the image to
   `ghcr.io/ryakel/harvestarr`, and then adds the tag and the release.

The image gets three tags: `0.1.0`, `0.1` and `latest`. Leave Version empty unless you want to choose it,
which is how 1.0.0 will come about, and how small features can go into a patch version. The last two move only after the pushed image has started on amd64
and arm64. If publishing fails halfway, run it again.

The version is not written in the source. A build that isn't a release calls itself `0.0.0-dev`.

## Dependencies

Dependabot opens pull requests: every day for Python packages, every week for the interface, base images
and GitHub Actions. Versions less than five days old wait, except yt-dlp and security fixes. Updates to
what is shipped are `fix(deps)`, so they lead to a new version.

Small updates (minor and patch versions) merge themselves once every required check has passed. These wait
for a person: major versions, base images, and yt-dlp's first version of a year, which counts as major.
Nothing is released by itself.

## What stops a release

- Any failing test, including those with real Sonarr, Radarr and Prowlarr.
- A high or critical vulnerability that has a fix, in the image or in the locked packages. The images for
  both platforms are scanned again just before they are pushed.

Vulnerabilities without a fix don't stop it, because nothing can be done about them yet. `trivy.yaml` holds
these rules.

`main` only accepts changes whose `test`, `image` and `commits` checks have passed, and in which CodeQL
finds no new high or critical security problem in our own code.
