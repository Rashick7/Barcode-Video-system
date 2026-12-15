from pythonforandroid.recipe import PyProjectRecipe


class ReportLabRecipe(PyProjectRecipe):
    version = "5.0.1"
    url = "https://files.pythonhosted.org/packages/source/r/reportlab/reportlab-{version}.tar.gz"
    depends = ["python3", "pillow", "charset-normalizer"]
    site_packages_name = "reportlab"


recipe = ReportLabRecipe()
