# Publishing a release

1. Prepare the next stable version's `## [x.y.z]` section in `CHANGELOG.md`.
   Ask the owner to approve the version and the full SHA of the current
   `origin/master` commit that the release covers.
2. Open a release pull request for the changelog and run the repository's
   merge gate. Confirm that `origin/master` still points to the approved SHA
   before merging. If it has moved, ask the owner to approve the new end point.
3. After the release pull request merges, run
   `scripts/release publish <x.y.z> --merge <full release merge SHA> --end-point <full approved SHA>`
   from a checkout containing the release script. The script uses Git and the
   authenticated GitHub CLI. It reads the notes from the merged changelog,
   pushes the annotated tag, and prints the URL of the GitHub release.
4. Open the printed URL and confirm the title and tag are both `vX.Y.Z` and
   the notes match the approved changelog section.

If publication stops after tagging or pushing, resolve the reported error and
rerun the same command. A matching annotated tag from the previous attempt can
be reused. If the tag or release conflicts with the approved values, leave
the remote tag in place and report the conflict to the coordinator.
