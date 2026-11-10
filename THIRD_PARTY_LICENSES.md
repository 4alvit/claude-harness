# Third-party licenses

The root [MIT license](LICENSE) applies to project-authored material. It does
not replace the licenses, copyright notices or attribution requirements of
third-party material. Preserve the following notices when redistributing the
corresponding files.

- **Browsentic integration:** adapted tool names and input schemas from
  `imshaikot/browsentic` v0.9.0, commit
  `52cf3430f23d2b1b3fd0e79d3c92d51fc6991edc`. See
  [NOTICE](browsentic/NOTICE) and the retained
  [Apache-2.0 license](browsentic/UPSTREAM-LICENSE).
- **Android input helper patches:** source patches for Google ARTEMIS, based on
  commit `351ca8422f7b5b54e80a9c1ce03a222e02415b6b`. Preserve upstream copyright
  notices and modification notices in the patch files, their provenance records,
  and the [input-focus license](mobile/helper-patches/input-focus/LICENSE) and
  [targeted-input license](mobile/helper-patches/targeted-input/LICENSE)
  (Apache-2.0). Each patch directory documents its provenance and modifications.
- **Free API catalog:** the snapshot from `mnfst/awesome-free-llm-apis` is
  distributed under [CC0-1.0](catalogs/free-llm-apis/LICENSE). Its pinned source,
  revision and digest are recorded in
  [source.json](catalogs/free-llm-apis/source.json).

This inventory covers the bundled notices listed above, not a dependency SBOM.
Separately installed tools, dependencies, model weights and external services
retain their own licenses and terms. Installing an optional integration does
not relicense its upstream software under the root project license.
