# Release Guide

This guide explains how to release a new version of kobodl.

## Prerequisites

Before creating a release, ensure you have:

- Write access to the GitHub repository
- uv installed locally (`brew install uv`)
- A clean working directory with all changes committed
- All tests passing on the main branch

## Release Process

### 1. Update the Version Number

The version is defined in `pyproject.toml`. Update it using one of these commands:

```bash
# For a patch release (0.13.0 -> 0.13.1)
uv version patch

# For a minor release (0.13.0 -> 0.14.0)
uv version minor

# For a major release (0.13.0 -> 1.0.0)
uv version major

# Or set a specific version
uv version 0.14.0
```

This will automatically update the version in [pyproject.toml](pyproject.toml#L15).

### 2. Commit the Version Change

```bash
git add pyproject.toml
git commit -m "Bump version to $(uv version --short)"
git push origin main
```

### 3. Create a Git Tag

Create a tag matching the version number. **Important:** Use the format `0.x.x` (without the `v` prefix) to match recent releases:

```bash
# Get the current version
VERSION=$(uv version --short)

# Create and push the tag
git tag $VERSION
git push origin $VERSION
```

**Note:** Earlier releases used the `v` prefix (e.g., `v0.6.0`), but recent releases use just the version number (e.g., `0.12.0`). For consistency, use the format without `v`.

### 4. Create a GitHub Release

1. Go to https://github.com/subdavis/kobo-book-downloader/releases/new
2. Select the tag you just pushed
3. Set the release title to the version number (e.g., `0.14.0`)
4. Write release notes describing the changes:
   - New features
   - Bug fixes
   - Breaking changes (if any)
   - Dependency updates
   - Contributors (if applicable)

5. Click "Publish release"

### 5. Automated Build and Deployment

Once you publish the release, the GitHub Actions workflow ([.github/workflows/release.yml](.github/workflows/release.yml)) will automatically:

1. **Publish to PyPI**: Build and upload the package using uv
   - Requires `TWINE_PASSWORD` secret to be configured in the repository
   - Package will be available at https://pypi.org/project/kobodl/

2. **Build Platform-Specific Executables**: Use PyInstaller to create standalone binaries for:
   - Windows (kobodl-windows.exe)
   - macOS (kobodl-macos)
   - Ubuntu Linux (kobodl-ubuntu)

3. **Upload Release Assets**: The executables will be automatically attached to the GitHub release

### 6. Verify the Release

After the workflow completes (usually 5-15 minutes):

1. Check that the PyPI package is published: https://pypi.org/project/kobodl/
2. Verify the release assets are attached to the GitHub release
3. Test installation:
   ```bash
   pipx install kobodl==$(uv version --short)
   ```
4. Test the pre-built binaries by downloading them from the release page

## Troubleshooting

### PyPI Upload Fails

If the PyPI upload fails, verify:
- The `TWINE_PASSWORD` secret is set correctly in GitHub Settings → Secrets
- The token has the correct permissions
- The version number hasn't been used before (PyPI doesn't allow re-uploading the same version)

### Build Workflow Fails

If the PyInstaller build fails:
- Check the GitHub Actions logs for the specific error
- The build matrix runs on Python 3.11 for all platforms
- Ensure the pyinstaller command in `.github/workflows/release.yml` is up to date

### Wrong Tag Format

If you accidentally created a tag with the wrong format:
```bash
# Delete the local tag
git tag -d 0.14.0

# Delete the remote tag
git push origin :refs/tags/0.14.0

# Create the correct tag
git tag 0.14.0
git push origin 0.14.0
```

## Version Numbering

This project uses [Semantic Versioning](https://semver.org/):

- **MAJOR** version (X.0.0): Incompatible API changes or breaking changes
- **MINOR** version (0.X.0): New functionality in a backward-compatible manner
- **PATCH** version (0.0.X): Backward-compatible bug fixes

Given the current version is `0.13.0`, the project is still in initial development (0.x.x), so breaking changes may occur in minor releases.

## Release Checklist

Use this checklist when creating a release:

- [ ] All changes merged to main branch
- [ ] Tests passing on main
- [ ] Version bumped in pyproject.toml
- [ ] Version change committed and pushed
- [ ] Git tag created and pushed (format: `0.x.x`)
- [ ] GitHub release created with release notes
- [ ] Workflow completed successfully
- [ ] PyPI package published
- [ ] Release assets uploaded to GitHub
- [ ] Installation tested

## Docker Images

The project also publishes Docker images to GitHub Container Registry (ghcr.io/subdavis/kobodl). The Docker build is handled by a separate workflow and should be triggered automatically on release.

Users can pull the latest image with:
```bash
docker pull ghcr.io/subdavis/kobodl:latest
```

## Support

If you encounter issues during the release process:
- Check the [build workflow](.github/workflows/build.yml) and [release workflow](.github/workflows/release.yml)
- Review recent GitHub Actions runs for errors
- Open an issue if you discover problems with the release process
