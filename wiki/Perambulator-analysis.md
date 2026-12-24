A quick check that the perambulators a run produced are physically sane. `analyze_perambulators.py` reads every
perambulator HDF5 file of a job (see [HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files)), and for each one writes a PDF with the
**pion two-point function** $`{C(t)}`$ of that source time and its **effective mass**, together with two checks of
the data based on $`{\gamma_5}`$-hermiticity. It runs by itself at the end of every `perams` and `gen_perams` job
submitted with `run_jobs.py --analyze`, or by hand at any time later, for a job id or for a folder of HDF5 files.

It is a look at one configuration, not a measurement: there are no error bars and no fits. To check that two runs of the same job
agree, e.g. before and after an update of quda_laph, see [Comparing jobs](https://github.com/Tag-E/distillation_workspace/wiki/Comparing-jobs).

## Running it

### At the end of the job: `--analyze`

```bash
fyn run generate_jobs.py --yaml run_details/my_run.yaml
fyn run run_jobs.py --yaml run_details/my_run.yaml --analyze
```

Every `perams` and `gen_perams` job then ends, right after the check of its HDF5 files, with the analysis of the
perambulators it wrote, and the PDFs are in `quda-laph-run/run_analysis/` when the job is done. Without
`--analyze`, the jobs run exactly as before. See [How it runs inside a job](#how-it-runs-inside-a-job).

### By hand, later

On a login node (fyn installs numpy, h5py and matplotlib, see
[Running quda_laph jobs](https://github.com/Tag-E/distillation_workspace/wiki/Running-quda_laph-jobs#python-and-fyn)), from `quda-laph-run/`:

```bash
fyn run analyze_perambulators.py --jobid 15886319                 # the perambulators of SLURM job 15886319
fyn run analyze_perambulators.py --h5-dir /p/scratch/.../h5_data/A653/perambulators/cfg2000
fyn run analyze_perambulators.py --manifest <run dir>/h5_check/<job folder>/manifest.json --jobid 15886319
```

| Option | Effect |
| --- | --- |
| `--jobid ID` | Analyse the perambulators of the job `ID`. Its run log, found through its copy `quda-laph-run/run_logs/*_jobid_<ID>.log` (whose `This file` line leads to the run log itself, if it still exists; see [Run logs](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#where-the-run-logs-are)), names the manifest of the job's HDF5 files in the `Manifest   :` line of its HDF5 check (or, for a job of the time of the conversion, of its HDF5 conversion), and the manifest lists the job's HDF5 files. With `--manifest` or `--h5-dir`, it only names the PDFs. |
| `--manifest FILE` | Analyse the perambulator files of this manifest (what the job itself does). |
| `--h5-dir DIR` | Analyse every perambulator HDF5 file below `DIR`, searched recursively. Generalized perambulators, eigenvectors and eigenvalues are skipped. |
| `--output-dir DIR` | Where the PDFs go; default `quda-laph-run/run_analysis/`. |
| `--run-log FILE` | Append the summary to this run log (the job passes its own). |
| `--tolerance X` | The largest relative deviation of a passed check; default `1e-4` (see [The checks](#the-checks)). |

Each PDF is named `<job id>_<HDF5 file name>.pdf`, e.g.
`15886319_perambulator_ud_tsrc12_ensopenlat-l24t96_cfg1000.pdf`. The job id is `--jobid`, or, with `--h5-dir`
alone, the job that wrote the file (its attribute `slurm_job_id`). An existing PDF of the same name is replaced.

The summary, printed and appended to the run log, lists every file with its checks:

```text
--- Perambulator analysis (wiki/Perambulator-analysis.md) ---
Started    : 2026-11-20 16:40:32
Input      : manifest /p/scratch/.../h5_check/gen_perams_cfg1000_timestamp20261120_143005/manifest.json
Output     : /p/project1/.../distillation_workspace/quda-laph-run/run_analysis
Files      :
  ok        /p/project1/.../run_analysis/15886319_perambulator_ud_tsrc0_ensopenlat-l24t96_cfg1000.pdf
            tsrc 0, C(tsrc) = 80.66, gamma5 checks: equal times 1.4e-12, vs tsrc 12 2.8e-11
  ok        /p/project1/.../run_analysis/15886319_perambulator_ud_tsrc12_ensopenlat-l24t96_cfg1000.pdf
            tsrc 12, C(tsrc) = 81.26, gamma5 checks: equal times 3.8e-12, vs tsrc 0 2.8e-11
Status     : ok - 2 PDF(s) written, every gamma5 check passed
```

Exit status: 0 when every file is plotted and every check passes; 1 when a file is missing (a required one of the
manifest), cannot be read, or fails a check; 2 when the analysis cannot run at all (no run log, no manifest, no
perambulator file).

## The physics

The notation is that of the distillation paper, M. Peardon et al., *A novel quark-field creation operator
construction for hadronic physics in lattice QCD*, Phys. Rev. D 80, 054506 (2009),
[arXiv:0905.2160](https://arxiv.org/abs/0905.2160); equation numbers refer to it.

On each time slice $`{t}`$, the $`{N_\mathrm{ev}}`$ lowest eigenvectors $`{v_k(t)}`$ of the 3D gauge-covariant
Laplacian are the columns of $`{V(t)}`$. The **perambulator** is the quark propagator between them (Eq. 13),

```math
\tau(t, t_0) = V^\dagger(t)\, M^{-1}(t, t_0)\, V(t_0) ,
```

a $`{4 N_\mathrm{ev} \times 4 N_\mathrm{ev}}`$ matrix in (eigenvector, spin), with $`{M}`$ the Wilson-clover Dirac
matrix. The HDF5 file of the source time $`{t_0}`$ holds it as `peram[t, n, k, a, b]`
$`{= \tau(t, t_0)^{nk}_{ab}}`$.

**The meson correlator.** A meson operator built from distilled quark fields, $`{\bar u\, \Box\, \Gamma\, \Box\, d}`$
with $`{\Box = V V^\dagger}`$, gives after the Wick contraction (Eq. 11)

```math
C(t, t_0) = \mathrm{Tr}\left[ \Phi(t)\, \tau(t, t_0)\, \Phi(t_0)\, \tau(t_0, t) \right] , \qquad \Phi(t) = V^\dagger(t)\, \Gamma\, V(t) ,
```

a trace over (eigenvector, spin), with the "elemental" $`{\Phi}`$ of Eq. 12.

**The elemental of the pion at rest.** For the pion $`{\Gamma = \gamma_5}`$, which acts on spin only, and the
projection to zero momentum is the plain sum over the sites $`{\vec x}`$ of the time slice, which the product
$`{V^\dagger V}`$ already does. The eigenvectors of a Hermitian operator are orthonormal, so

```math
\Phi(t)^{kl}_{ab} = \Big( \sum_{\vec x} v_k(\vec x, t)^\dagger\, v_l(\vec x, t) \Big) (\gamma_5)_{ab} = \delta_{kl}\, (\gamma_5)_{ab} :
```

the identity in eigenvector space times $`{\gamma_5}`$ in spin space. The eigenvectors are not needed at all.
(Checked on real data: $`{\max \lvert V^\dagger V - 1 \rvert \approx 6 \times 10^{-15}}`$. With momentum or
derivatives in the operator, $`{\Phi}`$ is no longer trivial; that is not done here.)

**γ5-hermiticity.** The Wilson-clover Dirac matrix obeys $`{M^\dagger = \gamma_5 M \gamma_5}`$, so
$`{M^{-1}(t_0, t) = \gamma_5\, [M^{-1}(t, t_0)]^\dagger\, \gamma_5}`$. $`{\gamma_5}`$ acts on spin and $`{V}`$ on
space and colour, so they commute, and

```math
\tau(t_0, t) = \gamma_5\, \tau(t, t_0)^\dagger\, \gamma_5 ,
```

with the dagger taken over the combined (eigenvector, spin) index. The propagator from the sink back to the source
is never computed: it is the forward one, conjugated.

**The result.** With $`{\gamma_5^2 = 1}`$ and the cyclicity of the trace,

```math
C(t) = \mathrm{Tr}\left[ \gamma_5\, \tau\, \gamma_5\, \gamma_5\, \tau^\dagger\, \gamma_5 \right] = \mathrm{Tr}\left[ \tau(t, t_0)\, \tau(t, t_0)^\dagger \right] = \sum_{n, k, a, b} \left\lvert \tau(t, t_0)^{nk}_{ab} \right\rvert^2 ,
```

the squared norm of the time slice `peram[t]`, positive by construction. Two signs that Eq. 11 leaves out cancel:
the closed quark loop gives $`{-1}`$, and the conjugate of $`{\bar d \gamma_5 u}`$ is $`{-\bar u \gamma_5 d}`$ (in
Euclidean space $`{\gamma_4 \gamma_5^\dagger \gamma_4 = -\gamma_5}`$). The flavor of the perambulator tells which
quarks these are: `ud` gives the pion; `s` would give the connected part of a pseudoscalar of two degenerate strange
quarks (no disconnected diagram), and `c` that of two charm quarks. The title of the PDF names the correlator
accordingly: "Pion correlator", "Connected s-sbar pseudoscalar correlator" or "Connected c-cbar pseudoscalar
correlator".

## What the plot shows

Each PDF is one page with three parts.

**Top: the correlator against the absolute sink time**, $`{C(t)}`$ on a log scale, the source time marked. Inserting the
energy eigenstates, $`{C(t) = \sum_n \lvert \langle 0 \vert O \vert n \rangle \rvert^2\, e^{-E_n (t - t_0)}}`$: at
large separations the lightest state, the pion, dominates, and $`{C}`$ falls on a straight line. With periodic or
antiperiodic boundary conditions in time (antiperiodic for the quarks makes the meson correlator periodic), the pion
also runs backwards around the lattice,

```math
C(\Delta t) \propto e^{-m_\pi \Delta t} + e^{-m_\pi (T - \Delta t)} \propto \cosh\left[ m_\pi \left( \Delta t - T/2 \right) \right] ,
```

so $`{C}`$ has its minimum at $`{t_0 + T/2}`$ (dotted line) and rises again after it.

**Middle: the effective mass** against the separation $`{\Delta t}`$ from the source (Eq. 29 with
$`{\delta t = 1}`$, in lattice units),

```math
m_\mathrm{eff}(\Delta t) = \ln \frac{C(t_0 + \Delta t)}{C(t_0 + \Delta t + 1)} \quad \text{(forward)}, \qquad \ln \frac{C(t_0 - \Delta t)}{C(t_0 - \Delta t - 1)} \quad \text{(backward)} .
```

It is large at small $`{\Delta t}`$ (excited states, which die out faster), then forms a **plateau** at
$`{a m_\pi}`$, and bends down to 0 towards $`{\Delta t = T/2}`$, where the backward-running part catches up. The
two halves are independent data and must agree within the noise. On one configuration the scatter of the points
is the gauge noise of that configuration; for the pion the signal-to-noise ratio does not fall exponentially
(Lepage's argument), so the plateau stays visible far out.

With open boundary conditions, times do not wrap around: each half stops at the edge of the lattice.

**Bottom: the facts and the checks**: the file, the boundary condition (from the file's header), the records
missing from the file, and the two checks below, in red when something is wrong.

On the test run of the example above (`openlat-l24t96`, $`{N_\mathrm{ev} = 20}`$, one configuration),
$`{C(t_0) \approx 81}`$, the minimum is $`{\approx 4 \times 10^{-4}}`$ at $`{t_0 + 48}`$, and the plateau is at
$`{a m_\mathrm{eff} \approx 0.2}`$.

## The checks

Both checks use $`{\gamma_5}`$-hermiticity, which correct data obey up to the precision of the solver (about
$`{10^{-12}}`$ to $`{10^{-10}}`$ on real data). A wrong convention breaks it by $`{O(1)}`$: a $`{\gamma_4}`$ that
that was not removed (quda_laph computes $`{\tau \gamma_4}`$ and removes the $`{\gamma_4}`$ when it stores a record, see
[HDF5 files](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#gamma_4-and-missing-records)) gives a deviation of about 2, and so do swapped
spin or eigenvector indices or a wrong time slice. The relative deviation $`{\lVert A - B \rVert / \lVert B \rVert}`$
(Frobenius norms) passes when it is at most `--tolerance`, default `1e-4`.

- **Equal times**: $`{\tau(t_0, t_0) = \gamma_5\, \tau(t_0, t_0)^\dagger\, \gamma_5}`$, on the time slice
  `peram[t0]` of each file.
- **Across files**: $`{\tau(t_0, t_1) = \gamma_5\, \tau(t_1, t_0)^\dagger\, \gamma_5}`$, between the file of source
  time $`{t_1}`$ (its slice $`{t_0}`$) and the file of source time $`{t_0}`$ (its slice $`{t_1}`$). These come
  from two independent sets of inversions, so this check also catches files that were mixed up. Only files of the
  same family are compared: same ensemble and configuration, and the same header (quark action, smearing, gauge
  configuration) apart from the source time. Within a family, sorted by source time, each file is compared with the
  next one, and the last with the first, so every file is checked against up to two others.

A file whose records are not all on file (NaN, see the attribute `n_missing_records`) is still plotted, but its
$`{C(t)}`$ is then only a partial sum, which the plot and the summary say; a check that would need a missing record
is not done. A missing record leaves exactly $`{N_\mathrm{ev}}`$ NaN numbers (its vector over the sink eigenvector),
so a file with any other number of NaN than `n_missing_records` × $`{N_\mathrm{ev}}`$ is reported as inconsistent:
more NaN are NaN inside records that are on file (e.g. from an inversion that broke down), fewer mean that records
counted as missing hold numbers. A file without the attribute is not compared.

## How it runs inside a job

`run_jobs.py --analyze` sets the environment variable `QUDA_LAPH_RUN_ANALYZE=1` for every submit script it runs
(and `0` without the option, so that only the option decides). sbatch passes the environment of the submission on
to the job (SLURM's default, `--export=ALL`). At the end of the job script, after the HDF5 check,
`scripts/peram_analysis.sh` then:

1. does nothing if `QUDA_LAPH_RUN_ANALYZE` is not 1 (it prints `Perambulator analysis: not requested`), and skips
   the analysis if quda_laph failed (nothing was checked), or for a job of the earlier HDF5 conversion, which no
   longer runs;
2. loads the modules of `cluster.analysis_modules` (default `[matplotlib]`, see
   [The run_details yaml](https://github.com/Tag-E/distillation_workspace/wiki/The-run_details-yaml#cluster)) on top of those of the HDF5 check, which provide numpy
   and h5py, and checks that `python3` can import all three;
3. runs `analyze_perambulators.py --manifest <the job's manifest> --jobid <its job id>`, which writes the PDFs into
   `quda-laph-run/run_analysis/` of the repository and appends its summary to the run log.

The analysis **never changes the job's exit status**: a job whose data are on file stays a successful job. Its
outcome is the line `Analysis` of the Result block of the [run log](https://github.com/Tag-E/distillation_workspace/wiki/Run-logs#stage-3-job-end-compute-node):
`<n>s (ok)`, `<n>s (PROBLEMS found …)` (a check failed, or a file is missing), `<n>s (FAILED, exit code …)`,
`skipped (quda_laph failed)`, or `interrupted after <n>s` (the walltime ended during the analysis). It is quick
(about a second per file), but it runs inside the job's walltime.

A submit script can also be run by hand with the analysis:
`QUDA_LAPH_RUN_ANALYZE=1 bash jobs/<name>_timestamp<timestamp>/submit_job.sh`.

**Jobs generated before the analysis existed** were generated for the earlier HDF5 conversion too: `run_jobs.py`
finds them before it submits anything, lists them, and stops (see
[Files of the earlier conversion](https://github.com/Tag-E/distillation_workspace/wiki/HDF5-files#files-of-the-earlier-conversion)): generate them again with
`fyn run generate_jobs.py` (same `--yaml`, `--cfg` and `--cfg-range`). The `checks` and `merge` jobs of earlier
versions wrote no HDF5 files that are checked: `--analyze` only notes that it does nothing for them.

**Not tested on JURECA yet.** The analysis has been tested on synthetic files and on the real output of a test run
(see [Testing](https://github.com/Tag-E/distillation_workspace/wiki/Testing)), but not inside a JURECA job: check the first one for the module name of matplotlib
(`module spider matplotlib`; set `cluster.analysis_modules`), and that the variable reaches the job (the `.out`
file then shows `PERAMBULATOR ANALYSIS START` rather than `not requested`). `run_jobs.py` warns if `SBATCH_EXPORT`
is set to something other than `ALL`.

## Limitations

- Only the zero-momentum, local pion (or its analogue for other flavors): no momentum, no derivatives, no other
  $`{\Gamma}`$, since those need the eigenvectors and the elementals.
- Generalized perambulators (three-point functions) are not analysed. A `gen_perams` job's ordinary perambulators,
  those of its source and (when it inverts the sink leg) its sink time, are.
- One configuration: no error bars, no fit, no average over source times or configurations.
