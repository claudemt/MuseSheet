# Browser rendering dependency

`osmd.js` is the unmodified browser build from the npm package
`opensheetmusicdisplay@2.0.0`, at `package/build/opensheetmusicdisplay.min.js`.
SHA-256: `6db4be76cfc1499cabe8bccb409ff0c261fe7aa22c002d93ed61f29817bf6f22`.
The publisher's license and author list are included beside it.
The package's dependency notices are collected in
`opensheetmusicdisplay.min.js.LICENSE.txt`.

The editor loads the bundled copy locally. See the pinned source and notices
in [the upstream release](https://github.com/opensheetmusicdisplay/opensheetmusicdisplay/tree/0463b84f934f80f39fe400f3a56dada1ab3c393b).

## PDF.js

`pdfjs/` is the unmodified Mozilla PDF.js browser build (`pdf.min.js`,
`pdf.worker.min.js`, `cmaps/`, `standard_fonts/`), vendored for the local
original-score, exported, and filtered PDF previews. The upstream license is included at
`pdfjs/LICENSE`. The viewer wrapper lives in `../pdf-viewer.js` and
`../pdf-viewer.css`; fonts and CMaps are served from `/vendor/pdfjs/`.
