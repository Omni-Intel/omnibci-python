Publishing to TestPyPI and PyPI
===============================

Push one stable version tag after the release commit has reached ``master``. The tag build creates a GitHub Release and starts a separate publishing run. **Check both runs.** The build finishes when dispatch succeeds. The release is complete when the publishing run passes its final PyPI installation check.

Before tagging
--------------

* Merge the workflow and package changes into ``master``. Check the six platform jobs and the source build. Use a new version for each release.
* Update the root and backend Python and Cargo manifests, exact extras, backend dependencies, Python version constant, and lockfiles together. Check both SDK revision constants against the pinned SDK commit.
* Review ``README.pypi.md`` and the three backend descriptions in English. Keep the installation examples independent of the current release number.
* Confirm the four project names, GitHub environments, and publisher settings below. Restrict who can push to ``master``, create release tags, and edit workflows.

For example, after preparing version 0.4.1 and checking out its tested commit, run

.. code-block:: console

   git tag -s v0.4.1 -m "Release OmniBCI Python 0.4.1"
   git push origin refs/tags/v0.4.1

The tag must match the package version exactly. Branch pushes, pull requests, and manual build runs do not publish. A branch push skips duplicate builds only when the exact version tag already points at that commit at checkout time.

What runs automatically
-----------------------

1. ``build.yml`` tests the tagged commit and checks that it belongs to the history of ``master``. It validates one portable core wheel and three ABI3 wheels on each of six platforms. Source archives stay in the source build because backend archives include the private SDK source.
2. The release job records the tag, full commit SHA, and SHA256 digest of the wheel manifest in its summary. It creates a new GitHub Release with the 19 wheels. The dispatch job requests ``publish-pypi.yml`` on ``master`` directly with the repository token.
3. The publishing workflow checks the tag target, commit ancestry, release metadata, file set, and hashes against the build summary. It stages the same bytes for both indexes. Each upload job uses a dedicated GitHub environment and a short-lived OIDC credential.
4. After the TestPyPI uploads, the workflow checks all 19 remote hashes. A clean Linux environment downloads the four compatible wheels from TestPyPI with hash enforcement. NumPy comes separately from PyPI. The job installs ``omnibci[all]`` offline from the verified wheels, runs ``pip check``, and probes the three backends.
5. Only a successful TestPyPI verification enables production uploads. The workflow repeats the hash and installation checks against PyPI. A failed final check requires investigation because files may already be public.

Publisher settings
------------------

On each index, configure GitHub Trusted Publishing for owner ``Omni-Intel``, repository ``omnibci-python``, and workflow filename ``publish-pypi.yml``. Each GitHub environment allows only the ``master`` branch. No long-lived PyPI API token is required.

.. list-table::
   :header-rows: 1

   * - Project
     - TestPyPI environment
     - PyPI environment
   * - ``omnibci``
     - ``testpypi``
     - ``pypi``
   * - ``omnibci-eeg8``
     - ``testpypi-eeg8``
     - ``pypi-eeg8``
   * - ``omnibci-eeg32``
     - ``testpypi-eeg32``
     - ``pypi-eeg32``
   * - ``omnibci-trigger``
     - ``testpypi-trigger``
     - ``pypi-trigger``

Recovery
--------

If dispatch fails or only some wheels upload, keep the tag and release assets intact. Start a **new** run of `Publish Python wheels <https://github.com/Omni-Intel/omnibci-python/actions/workflows/publish-pypi.yml>`_ on ``master`` using the three values from the original tag build summary. A new run refreshes the index inventory. Retrying an old upload job can reuse a stale file list.

.. code-block:: console

   gh workflow run publish-pypi.yml --ref master -f tag=TAG -f commit=COMMIT_SHA -f digest=MANIFEST_SHA256

The workflow skips matching files and verifies both indexes even when no uploads are needed. If the index is still updating, wait for it to converge and start a fresh run. An unexpected file, a yanked file, or a conflicting hash stops publication. Investigate the discrepancy before releasing a corrected version. Never replace a published wheel or move a release tag.

Historical exception for 0.4.0
------------------------------

The first release used separate workflows for `TestPyPI <https://github.com/Omni-Intel/omnibci-python/actions/runs/51780158297>`_ and `PyPI <https://github.com/Omni-Intel/omnibci-python/actions/runs/51784514479>`_. The production core wheel includes an English description, so its hash differs from the GitHub and TestPyPI copies. The 18 native wheels match. Do not replay 0.4.0 through the unified workflow. Future builds include the English description before hashing.
