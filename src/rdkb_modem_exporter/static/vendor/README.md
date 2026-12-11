# Vendored: uPlot

- Project: https://github.com/leeoniya/uPlot (MIT, see `LICENSE.uPlot`)
- Version: **1.6.32**
- Source: npm tarball https://registry.npmjs.org/uplot/-/uplot-1.6.32.tgz
  (tarball sha256 `4b8a8191e425658e3ea8c8c1314b0fc679c861ee3a1af2b20c7b16ba50b5133d`)

| File | sha256 |
|---|---|
| `uPlot.iife.min.js` | `19c8d4c6ad88929a79f4ae49d6f7161566dfd0ba3d15cc495e974f787eb78f1f` |
| `uPlot.min.css` | `df630c6a8d6f8eeaff264b50f73ce5b114f646ffd9a0bb74f049b0a00135fa04` |
| `LICENSE.uPlot` | `8f989229699b4fe2f1a0432d0e9edc338a8a911e250e2d1b01ecd770a5f5b1bd` |

Files are taken unmodified from `package/dist/` of the tarball. To update, download the new
tarball, replace the files and update this table.

# Vendored: Material Design Icons (path data only)

- Project: https://pictogrammers.com/library/mdi/ (Pictogrammers; icons under the Apache License 2.0,
  see `LICENSE.mdi`)
- Version: npm package `@mdi/svg` **7.4.47**
- What is copied: the `d` attribute of 24 icons, unmodified, in `../icons.js` (no font, no SVG
  files, nothing loaded from a network). No brand icons.

To add an icon: copy the path of `svg/<name>.svg` from the same package version into `icons.js`.
