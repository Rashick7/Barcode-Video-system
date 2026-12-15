from pythonforandroid.recipe import PythonRecipe


class ReportLabRecipe(PythonRecipe):
    version = "5.0.1"
    url = "https://files.pythonhosted.org/packages/source/r/reportlab/reportlab-{version}.tar.gz"
    depends = ["python3", "setuptools", "pillow", "charset-normalizer"]
    call_hostpython_via_targetpython = False
    site_packages_name = "reportlab"
    setup_extra_args = ["--no-download-t1-files"]


recipe = ReportLabRecipe()
