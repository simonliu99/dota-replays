# Publishing a release

1. Prepare the next stable version's `## [x.y.z]` section in `CHANGELOG.md`.
   Ask the owner to approve the version and the full SHA of the current
   `origin/master` commit that the release covers.
2. Open a release pull request for the changelog and run the repository's
   merge gate. Confirm that `origin/master` still points to the approved SHA
   before merging. If it has moved, ask the owner to approve the new end point.
3. After the release pull request merges, run
   `scripts/release publish <x.y.z> --merge <full release merge SHA> --end-point <full approved SHA>`
   from a checkout containing the release script. Use Git with support for
   `git fetch --porcelain` and an authenticated GitHub CLI. The script reads
   the notes from the merged changelog,
   pushes the annotated tag, and prints the URL of the GitHub release.
4. Open the printed URL and confirm the title and tag are both `vX.Y.Z` and
   the notes match the approved changelog section.

If publication stops after tagging or pushing, resolve the reported error and
rerun the same command. A reusable tag must be unsigned and annotate the
approved merge with the exact version as its message. Leave a conflicting
remote tag in place and report the conflict to the coordinator.

Serialize release-tag changes through publication. The coordinator is the
only operator for the approved release, and other operators must wait until
the publish command finishes before changing release tags. GitHub checks
that the tag exists when creating the release. The object ID check and
release creation are separate operations.
