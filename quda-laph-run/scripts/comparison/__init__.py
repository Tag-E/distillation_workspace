"""The comparison of two runs of the same quda_laph job: the code behind quda-laph-run/compare_jobs.py.

Two runs of the same job (same ensemble, configuration, job type and input) should give the same numbers, up to
floating-point rounding and the tolerance of the iterative solvers. Comparing them after a change of quda_laph, of
QUDA, of the build or of the machine shows whether the change broke part of the calculation. The comparison reads
only HDF5 files, logs and input XMLs, and writes into its own output folder (wiki/Comparing-jobs.md).

The modules, in the order in which driver.compare() runs the sections:

    stats.py              difference statistics, verdicts, and the containers of the results (Check, Section)
    jobs.py               the two jobs: their manifests, files, logs and input XMLs (Job, load_job(), pair_files())
    inputs.py             section "inputs": the input XMLs, and the structure and metadata of every HDF5 file
    logs.py               section "logs": what the quda_laph logs say (eigenvalues, solver, plaquettes, timings)
    gauge.py              section "gauge": the smeared gauge field (links, SU(3), plaquettes)
    eigen.py              section "eigen": LapH eigenvalues and eigenvectors, and the Laplacian eigen-equation
    perambulators.py      section "perambulators": differences, gamma_5-hermiticity, the pion correlator
    gen_perambulators.py  section "gen_perambulators": differences per block, a pion three-point ratio
    report.py             the outputs: results.json, summary.txt and report.md
    driver.py             runs the sections and writes the outputs (compare())

Every section compares job A (the reference) with job B, and also checks each job on its own against physics that
holds independently of the other job (the Laplacian eigen-equation, gamma_5-hermiticity, the plaquette QUDA printed).
Each check ends with a verdict (stats.VERDICTS): IDENTICAL, NOISE, EXPECTED, SKIPPED, SUSPECT or FAIL.

The modules need numpy and h5py, the plots matplotlib (imported only when they are drawn). compare_jobs.py sets
HDF5_USE_FILE_LOCKING=FALSE before h5py is imported: the comparison only reads, and file locking fails on some
parallel file systems.
"""
