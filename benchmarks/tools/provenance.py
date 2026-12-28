"""Keep historical decisions pinned across the Groq-only package reorganization."""

# Each key is an original source fingerprint from 81e2b5f. Each value pins the
# same review logic after moving the worker and removing unused provider paths.
# This applies only to offline scoring. New runs and resumptions use exact IDs.
_REORGANIZED = {
    # Flow
    "a179181acc2e081fd654ac96ff4b2e87721a66cc678a388a51a145d6c6cb6c53": "b9c15cf99413628b13fba9efc786c4da1553405a744af30fd9234146a9332317",
    # Regressions (now includes the shared patch reader)
    "365395081d2285418efb3c4f9b546eb9d8d16ac1ae14dbab869d5a07eeb3f2d2": "997bc2fa2082ff07bed5bebcd760ddf6c7cae7ca0b1b5063f1ac40f3798d649c",
    # Cloud
    "449701735133452064317376fb5baf72f65996a3ef5dca8c8dc6a952fdac5f46": "bf18f1945b1cdf9d08cba0d8d15d0480ca7368c48429b7283e6a3234c83f25d6",
    # Properties
    "ac2529b6dcaa24a4612db8b1dfd2f573bfd8a853788e1bba562f0a962ebd0d0a": "0158b0ca7f4f6d25c082dd23c226e4ddadc92709518562542c400158115b245c",
}


def matches_archive(recorded: str, current: str) -> bool:
    return recorded == current or _REORGANIZED.get(recorded) == current
