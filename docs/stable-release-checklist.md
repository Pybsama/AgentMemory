# Stable release checklist

Use this checklist for each stable patch or minor release. Start with a new version and a clean validation run. See [past release evidence](PROJECT_STATUS.md) and the [publishing runbook](publishing.md) for context.

## Before validation

- [ ] Review open regressions, data safety, upgrade and restore behavior, project isolation, and client coverage. Report the exact clients tested.
- [ ] Update the package version, lockfile, server manifest, PyPI instructions, changelog and `docs/RELEASE_NOTES.md`. Keep public download links on the last published version until the new files are verified.
- [ ] Run core tests, browser tests, clean setup, and wheel and source installation checks. Inspect package contents and dependencies. Confirm both trusted publishers and protected environments.
- [ ] Merge after green CI. Run the following from the checked-out final `main` commit and keep it unchanged through publication. Stop after any error or mismatched commit. Use the validated pair from Actions throughout.

## Validate and rehearse

```powershell
$version = (uv run --no-project --python 3.12 python -c "import tomllib; print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])")
if ($LASTEXITCODE -or $version -notmatch '^\d+\.\d+\.\d+$') { throw "Expected a stable version" }
gh workflow run release-validation.yml --ref main -f channel=stable
gh run list --workflow release-validation.yml --limit 3
$validation = Read-Host "Stable validation ID"
gh run watch $validation --exit-status
if ($LASTEXITCODE) { throw "Validation failed" }
$sha = gh run view $validation --json headSha --jq .headSha
if ($sha -ne (git rev-parse HEAD)) { throw "Check the validation commit" }
$folder = "dist/validated-$validation"
gh run download $validation --name validated-pair --dir $folder
if ($LASTEXITCODE -or (Get-Content "$folder/COMMIT" -Raw).Trim() -ne $sha) { throw "Check artifact" }
$env:RELEASE_CHANNEL = "stable"
uv run --no-project --python 3.12 python scripts/release_gate.py $folder
if ($LASTEXITCODE) { throw "Check pair" }
gh workflow run publish-testpypi.yml --ref main -f channel=stable -f validation_run=$validation
gh run list --workflow publish-testpypi.yml --limit 3
$testRun = Read-Host "Stable TestPyPI ID"
gh run watch $testRun --exit-status
if ($LASTEXITCODE) { throw "Rehearsal failed" }
```

## Publish once

- [ ] Confirm Windows, Linux and macOS logs, matching commit and SHA-256 values, successful TestPyPI installation and approved release notes.
- [ ] Create a public, final GitHub release with the verified assets. Check the tag, download links and release type before dispatching PyPI.

```powershell
gh release create "v$version" --target $sha --title "AgentMemory v$version" --notes-file "$folder/RELEASE_NOTES.md" "$folder/agentmemory_local-$version-py3-none-any.whl" "$folder/agentmemory_local-$version.tar.gz" "$folder/SHA256SUMS"
if ($LASTEXITCODE) { throw "Check GitHub release" }
gh workflow run publish-pypi.yml --ref main -f channel=stable -f validation_run=$validation -f test_run=$testRun
gh run list --workflow publish-pypi.yml --limit 3
$publishRun = Read-Host "Stable PyPI ID"
gh run watch $publishRun --exit-status
if ($LASTEXITCODE) { throw "Publication failed" }
uv run --no-project --python 3.12 python scripts/release_gate.py $folder --index pypi
if ($LASTEXITCODE) { throw "Check production hashes" }
Remove-Item Env:RELEASE_CHANNEL
```

- [ ] Install the exact version from PyPI in a fresh environment and run `agentmemory doctor --mcp --json` in a disposable Git project.
- [ ] Run `publish-mcp-registry.yml` with `dry_run=true` first. After success run with `dry_run=false` and verify the registry entry.
- [ ] Record the validation, rehearsal, publication and registry runs, checksums and client evidence. Update the public installation examples, badge, links and release status together. If published bytes must change, use a new version.
