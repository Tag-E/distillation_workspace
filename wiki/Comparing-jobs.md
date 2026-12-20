Two runs of the same job (same ensemble, configuration, job type and input) must give the same numbers, up to
floating-point rounding and the tolerance of the iterative solvers. `compare_jobs.py` compares two such runs and
writes a report of where, and by how much, they differ. Run the same job twice and compare:
- before and after an update of quda_laph, of QUDA or of the build;
- on two machines;
- in the two contraction modes of the generalized perambulators.

If the comparison finds only noise, the change broke nothing.

Besides comparing job B with job A, it checks each job on its own against physics that holds whatever the other job
says: the eigen-equation of the LapH Laplacian, $`{\gamma_5}`$-hermiticity of the perambulators, and the plaquettes
that quda_laph printed while it smeared the gauge field. So the comparison also shows whether both jobs are right,
not only whether they agree.

## Running it

From `quda-laph-run/`, on a login node (fyn installs numpy, h5py and matplotlib, see
[Running quda_laph jobs](https://github.com/Tag-E/distillation_workspace/wiki/Running-quda_laph-jobs#python-and-fyn)):

```bash
fyn run generate_jobs.py --yaml run_details/my_run.yaml   # the same job, twice: e.g. before and after a rebuild
fyn run run_jobs.py --yaml run_details/my_run.yaml
fyn run compare_jobs.py                                   # once both jobs have ended
```

The comparison is written to `quda-laph-run/run_analysis/comparison_<job id A>_<job id B>/`. It holds:
- `report.md`: the report, with its figures `eigen.png`, `perambulators.png` and `gen_perambulators.png`;
- `summary.txt`: the verdict of every check, also printed;
- `results.json`: every number, for scripts.

Running the same comparison again replaces the folder's files. Job A is the reference (the older job); job B is
checked against it.

The comparison reads both jobs' HDF5 files completely. It reads them one time slice, or one block, at a time, so its
memory stays small (about 150 MB for a $`{24^3 \times 96}`$ lattice with 20 eigenvectors, which takes about 25 s).
Its time grows with the size of the files: run it where the files are.

## Choosing the two jobs

| Option | Effect |
| --- | --- |
| (none) | The two most recent runs of the same job (see below). |
| `--jobids OLD NEW` | The jobs with these SLURM job ids. `OLD` is the reference (job A), `NEW` is checked against it (job B). Each is found through its run log in `quda-laph-run/run_logs/`, as for `analyze_perambulators.py --jobid` ([Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis#by-hand-later)). |
| `--manifests OLD NEW` | The jobs with these manifests (`<run dir>/h5_check/<job folder>/manifest.json`), for jobs whose run logs are not in `run_logs/`. The job ids are then those the HDF5 files record (attribute `slurm_job_id`). |
| `--list` | List the jobs of `run_logs/`, the most recently submitted first, and stop. A job marked `yes` can be compared. |
| `--output-dir DIR` | Where the comparison folder is made; default `quda-laph-run/run_analysis/`. |
| `--run-logs-dir DIR` | The `run_logs/` folder to look in; default `quda-laph-run/run_logs/` (e.g. that of another checkout). |
| `--skip SECTION` | Leave a section out (repeatable): `inputs`, `logs`, `gauge`, `eigen`, `perambulators`, `gen_perambulators`. |

**The default pair.**
- Job B is the most recently submitted *finished* job: a `perams` or `gen_perams` job whose run log names the
  manifest of its HDF5 files, i.e. one that has reached its HDF5 check.
- Job A is the most recent finished job submitted before it with the same ensemble, configuration, job type and
  lattice.

With one job per run, these are the two most recent jobs. With several configurations per run, a job is never paired
with another configuration. When job B has no earlier run, the comparison stops and says so: name the jobs with
`--jobids` then.

**Which jobs can be compared.**
- The `checks` and `merge` jobs of earlier versions (workspace commit `5f70b9d` and before) wrote no data of their
  own, so they cannot be compared.
- Two jobs must be on the same ensemble, configuration and lattice; otherwise the comparison stops with exit
  status 2.
- Jobs of different types (a `perams` and a `gen_perams` job) share their gauge field, eigenvectors and
  perambulators, which are compared.
- A job of the time of the binary output (before quda_laph 3710ed8, with HDF5 files of the earlier conversion) can be
  compared too, except its smeared gauge field, which was never converted.

## What is compared

Each section compares job B with job A, and checks each job on its own. Every check ends with a verdict (see
[Reading the report](#reading-the-report)).

| Section | Job B against job A | Each job on its own |
| --- | --- | --- |
| `inputs` | The input XMLs, without the tags that only name output files (`FileNameStub`, `SmearedQuarkFileStub`, …) and with only the file name of the gauge configuration. Every pair of HDF5 files: datasets, shapes, types, axis datasets, and attributes, except those that record who wrote the file and when (`written_at`, `slurm_job_id`, …). | Every required file is on disk. |
| `logs` | The eigenvalues printed by the eigensolver. The number of GCR solves, their iteration counts and their final residuals. The plaquette of the configuration. Timings and tune-cache saves, for information. | The printed eigenvalues equal those of the HDF5 file (to the 15 printed decimals). |
| `gauge` | Every smeared link, spatial and temporal. | Every link in SU(3). The plaquettes computed from the file equal those quda_laph printed after the smearing (quda_laph 3710ed8 and later). |
| `eigen` | The eigenvalues. Every eigenvector, $`{\lVert v_B - v_A \rVert}`$ and $`{1 - \lvert\langle v_A \vert v_B\rangle\rvert}`$. The eigenvector space of every time slice (the smallest singular value of the overlap matrix). | The eigenvalue file equals the eigenvector file's copy. Orthonormality. The phase convention. The Laplacian eigen-equation, with its negative control. |
| `perambulators` | Every file and every sink time. The element-wise differences. The pion correlator and its effective mass. | $`{\gamma_5}`$-hermiticity, with its negative control. No missing records. |
| `gen_perambulators` | Every file, and every block (Dirac matrix, momentum, insertion time) on its own, so that a wrong index cannot hide in the total. | The pion three-point ratio $`{R(t)}`$ (for information; it must agree between the jobs). No missing records. |

The thresholds, each next to its check in `quda-laph-run/scripts/comparison/` with its reason:

| Quantity | NOISE below | FAIL from |
| --- | --- | --- |
| eigenvalues (relative) | $`{10^{-12}}`$ | $`{10^{-8}}`$ |
| eigenvectors $`{1 - \lvert\langle v_A \vert v_B\rangle\rvert}`$ | $`{10^{-10}}`$ | $`{10^{-4}}`$ |
| gauge links, $`{\max \lvert U_B - U_A \rvert}`$ | $`{10^{-12}}`$ | $`{10^{-6}}`$ |
| (generalized) perambulators (relative) | $`{10^{-6}}`$ | $`{10^{-4}}`$ |
| GCR final residuals (relative) | $`{0.05}`$ | $`{0.5}`$ |

Between the two thresholds the verdict is SUSPECT.

## The physics checks

### The Laplacian eigen-equation

quda_laph computes, on every time slice, the lowest eigenvectors of minus the
gauge-covariant Laplacian of the smeared spatial links:

```math
-\Delta v(x) = -\sum_{k=1}^{3} \left[ U_k(x)\, v(x+\hat k) + U_k(x-\hat k)^\dagger\, v(x-\hat k) - 2\, v(x) \right] = \lambda\, v(x)
```

The comparison builds $`{-\Delta}`$ from the job's own smeared gauge field and computes
$`{\lVert -\Delta v - \lambda v \rVert / \lVert \lambda v \rVert}`$ for every eigenvector. This tests the
eigenvectors, the eigenvalues, the gauge field, and the layout of both files at once. It must be at most
$`{10^{-8}}`$; real data give about $`{10^{-11}}`$.

As a negative control, the same is computed with every link transposed, $`{U \to U^T}`$: it must fail (real data give
about 36). This shows that the check can tell the two conventions of a link apart.

### Hermiticity of the perambulators

The Wilson-clover Dirac matrix obeys
$`{M^\dagger = \gamma_5 M \gamma_5}`$, so the perambulators obey $`{\gamma_5}`$-hermiticity:

```math
\tau(t_1, t_2) = \gamma_5\, \tau(t_2, t_1)^\dagger\, \gamma_5
```

at equal times and between every two source times of a job (see
[Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis#the-checks)). It
holds exactly for the exact inverse, so its violation measures the solver error of the job. That is the noise
yardstick of the comparison: two runs of the same job should differ by about as much, or less.

As a negative control, $`{\gamma_4}`$ is multiplied back onto $`{\tau}`$ (as if quda_laph's trailing $`{\gamma_4}`$
had not been removed): that must break the check.

### The plaquettes

quda_laph 3710ed8 and later prints the mean spatial and temporal plaquettes of the smeared
field right after the smearing. The plaquettes computed from the HDF5 file must equal them to the 12 printed
decimals. This tests which axis of the file is which direction, and which colour index is the row of a link: with
every link transposed, the trace of a plaquette multiplies the same links in another order.

### The pion three-point ratio

For $`{G = \gamma_4}`$ at $`{q = 0}`$, the vector charge, the ratio

```math
R(t) = \frac{\sum \overline{\tau(t_\mathrm{snk}, t_\mathrm{src})}\; J_{\gamma_4}(t_\mathrm{snk}, t, t_\mathrm{src}; 0)}{\sum \lvert \tau(t_\mathrm{snk}, t_\mathrm{src}) \rvert^2}
```

is the pion's three-point function over its two-point function (with $`{\gamma_5}`$-hermiticity for the antiquark
line). Between source and sink it forms a plateau at about $`{1/Z_V}`$: the local vector current is not conserved
on the lattice.
- On one configuration it is indicative only: it is not a pass/fail check.
- It must agree between the jobs.
- A broken convention of the files (the $`{\gamma_4}`$ removal, the spin order, a Dirac-matrix or momentum index)
  would destroy the plateau.

## Reading the report

`report.md` starts with the overall verdict and the two jobs. Then come:
- a table of every check;
- one part per section, with what it compares and why, its checks with their numbers, its details (e.g. the lines
  of the input XMLs that differ, or the noise yardstick of the perambulators), and its figures;
- how to read the verdicts, and the limitations.

| Verdict | Meaning |
| --- | --- |
| IDENTICAL | Bit for bit the same, or a difference of exactly 0. |
| NOISE | Different, but below the noise threshold of the quantity. For a check of one job on its own: it passed. |
| EXPECTED | A difference that is explained and harmless; the detail says why (e.g. the eigenvalues that the earlier conversion copied, rounded, from the log). |
| SKIPPED | The check could not be made; the detail says why (e.g. a file that only one job has). |
| SUSPECT | Above the noise threshold, below the failure threshold. Not proof of a bug, but it must be explained. Inputs that differ are SUSPECT too. |
| FAIL | At or above the failure threshold, a NaN, a changed shape or attribute, or a failed physics check. |

The overall verdict is the worst one (EXPECTED counts as NOISE, SKIPPED as IDENTICAL). The exit status is:
- 0 when it is IDENTICAL or NOISE;
- 1 when it is SUSPECT or FAIL;
- 2 when the comparison could not run (no such job, no manifest, jobs of different configurations).

An example: the job of [Perambulator analysis](https://github.com/Tag-E/distillation_workspace/wiki/Perambulator-analysis),
run before and after quda_laph wrote its output in HDF5 itself. Job A had its files converted, job B wrote them in
HDF5 itself:

```text
--- Comparison of two jobs (wiki/Comparing-jobs.md) ---
Job A      : job 16018452 (gen_perams_cfg1000) (the reference)
Job B      : job 16018561 (gen_perams_cfg1000)
...
Perambulators: NOISE
  NOISE     perambulators: job B vs job A  (2.18e-12)
  NOISE     perambulators: no missing records
  NOISE     pion correlator: job B vs job A  (8.76e-14)
  NOISE     gamma5-hermiticity (job A)  (8.29e-11)
  NOISE     negative control: gamma_4 re-applied must fail (job A)  (1.48e+00)
  NOISE     gamma5-hermiticity (job B)  (8.29e-11)
  NOISE     negative control: gamma_4 re-applied must fail (job B)  (1.48e+00)
...
Verdict    : NOISE - the jobs agree to within numerical noise (rounding, solver tolerance): no part of the calculation changed.
Checks     : 7 IDENTICAL, 3 SKIPPED, 36 NOISE, 1 EXPECTED
Report     : .../quda-laph-run/run_analysis/comparison_16018452_16018561/report.md
```

The perambulators differ by $`{2 \times 10^{-12}}`$. That is ten times less than their $`{\gamma_5}`$-hermiticity
violation, which is the same in both jobs: the two builds made the same solver error, and differ only in the order
of their floating-point sums.

## Limitations

- **One configuration, one job.** A comparison of two runs shows that they agree, not that both are right. The
  checks of each job on its own test correctness independently of the other job.
- **The build is not recorded.** The run logs do not record the build of quda_laph: which commits the two jobs ran is
  up to the reader.
- **Generalized perambulators.** They are tested on their own only for $`{\gamma_4}`$ at zero momentum. For the
  other Dirac matrices and momenta, only their agreement between the jobs is tested.
- **Smeared gauge field.** It is compared only between HDF5 files: a job of the time of the binary output has none.
