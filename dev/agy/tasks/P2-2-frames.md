# P2-2: fast frame reading

Read `docs/03-autolabel-nhanh-va-an-toan.md` sections 3.2, 3.3 and 3.5. Implement them in that order, with tests as described there. Benchmark with `dev/bench/bench_frames.py` before and after; put both results in your reply.

Do not use Django ORM or the frame provider inside worker threads; threads only do HTTP. Order of saved results and content must be the same for concurrency 1 and 3.

Acceptance: `manage.py test cvat.apps.lambda_manager` passes in the dev server container.
