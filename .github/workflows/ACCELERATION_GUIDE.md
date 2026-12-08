# CI/CD Hardware Acceleration Guide

This document explains the hardware acceleration that the Meetily CI/CD workflows use.

## Overview

The workflows build for macOS on Apple Silicon only. Windows and Linux builds were removed in refactor Phase 0.1 (see [refactor plan](../../docs/architecture/refactor-plan.md#01-upgrade-pnpm-from-9159-to-11220)).

| Platform | Acceleration | Technology | Build target |
| --- | --- | --- | --- |
| **macOS** | GPU | Metal by default; CoreML available on Apple Silicon | `aarch64-apple-darwin` |

## macOS Builds (Metal GPU)

Metal is enabled by default for macOS builds. Apple Silicon builds can also use CoreML. The standard macOS package build needs no separate feature flag.

## Workflows

- `build.yml` (shared workflow) and `build-devtest.yml` still contain steps for Windows and Linux: the Vulkan SDK, the portable CMake hook and the portable cache. These steps have `if:` conditions for Windows or Linux runners, so they do not run on macOS. Refactor Phase 5 removes them.
- `build-macos.yml` builds macOS only.

## Technical Details

### Whisper Backends

The Whisper integration in `frontend/src-tauri/Cargo.toml` has these acceleration features:

```toml
metal = ["whisper-rs/metal"]
coreml = ["whisper-rs/coreml"]
cuda = ["whisper-rs/cuda"]
vulkan = ["whisper-rs/vulkan"]
hipblas = ["whisper-rs/hipblas"]
openblas = ["whisper-rs/openblas"]
```

Only `metal` (and CoreML) applies to the macOS build. The refactor removes the local Whisper and Parakeet models: transcription moves to an external STT service in Phase 4 (see [model interfaces](../../docs/architecture/model-interfaces.md)). After that phase, the build needs no acceleration features.

## Related Documentation

- [Building from Source](../../docs/BUILDING.md)
- [Workflow Overview](WORKFLOWS_OVERVIEW.md)
- [DevTest Workflow Guide](README_DEVTEST.md)
