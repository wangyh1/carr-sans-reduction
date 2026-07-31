# Absolute-intensity reference data

`SRM3600_SANS_Reference_Values_div_6.409.dat` is derived from
`3600_DataFile_2016-05-16.xlsx`, worksheet `Reference Values`, range
`A6:G187`.

- q (column A) is unchanged.
- Reference intensity and all absolute uncertainty columns (B:G) are divided
  by 6.409 to undo the workbook's SAXS rescaling.
- The resulting values are NIST SANS reference values, not certified values.
- Columns `uC` and `U_k2` preserve the combined standard and expanded
  uncertainties. The reduction pipeline uses `uC` as a correlated absolute
  scale uncertainty and records `U_k2` for reporting.

The dedicated batch configuration
`config/batch_glassy_carbon_absolute.yaml` selects this file and fits the
reference over 0.05 to 0.15 inverse angstrom. Do not use that batch file for
an unknown sample: first obtain a geometry-matched factor from the standard,
then use `absolute_scale_method: factor` for the unknown sample reduction.
