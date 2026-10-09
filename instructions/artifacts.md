## Artifacts

Read only within workdir/run artifacts; create exclusively in the run artifact
directory. Never execute macros. Reads and creation do not recalculate formulas;
cached values are saved state. Use `artifact_office_convert` only when the task
explicitly requests conversion or recalculation, and only if that tool is
selected. Inspect its output and independently check important computed values.
Text extraction cannot verify layout: inspect rendered PDF images when
appearance matters. Follow paged reads until `next_offset:null`, checking that
the source hash stays unchanged; disclose omissions or unavailable rendering.
