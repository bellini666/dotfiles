import pdb  # noqa: T100


# pdbpp replaces the stdlib pdb module at runtime and adds DefaultConfig.
class Config(pdb.DefaultConfig):  # ty: ignore[missing-attribute]
    sticky_by_default = True
