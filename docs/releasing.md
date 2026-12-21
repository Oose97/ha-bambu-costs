# Releasing

`main` is protected: changes land through a pull request that passes Validate.

A version goes out in two steps: pre-releases by themselves, the release by hand.

**Every merge is a pre-release.** Once Validate passes on `main`, the Release workflow
tags `vX.Y.Z-beta.N` and publishes it as a GitHub pre-release with generated notes.
`X.Y.Z` is the `version` in `custom_components/bambu_costs/manifest.json`; `N` counts up
by itself with every merge, so there is nothing to number by hand. HACS offers
pre-releases to anyone who has turned on beta versions for the repository, which makes
a change installable and testable before it is the version everyone gets.

**The release is cut by hand.** When the pre-release has proven itself, run the Release
workflow from the Actions tab (*Release → Run workflow*, on `main`). It tags `vX.Y.Z`
on the commit `main` is at, marks it the latest release, and writes notes covering
everything since the previous release. It refuses to run from another branch, for a
version that is already released, or before Validate has passed on that commit.

Bump `version` in the manifest with the first change after a release. Two kinds of
merge publish nothing:

- one made while the manifest still carries a version that is already released — a
  pre-release of a version that is out would sort before it;
- one that changes nothing the integration ships since the last pre-release —
  documentation, tests, the workflows themselves.

| On `main` | Manifest says | Published |
| --- | --- | --- |
| a merge | `1.6.1`, not yet released | `v1.6.1-beta.1` |
| another merge | still `1.6.1` | `v1.6.1-beta.2` |
| a documentation-only merge | still `1.6.1` | nothing |
| Release run by hand | `1.6.1` | `v1.6.1` |
| a merge | still `1.6.1` | nothing, until the version is bumped |

The manifest is the single source of truth — it is what Home Assistant and HACS actually
read, and the tags follow it rather than the other way round. A pre-release therefore
carries the same manifest version as the release it leads to; what tells them apart is
the tag HACS installed.
