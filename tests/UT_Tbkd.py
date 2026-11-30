import io
import unittest
from unittest import mock

# Module imports
from backend.Log import Log
from backend.Version import Version

try:
    import tbkd
except ImportError as ex:       # flask or flasgger are not installed here
    tbkd = None
    IMPORT_ERROR: str = str(ex)


@unittest.skipIf(tbkd is None, "tbkd needs flask and flasgger")
class UT_Tbkd(unittest.TestCase):

    def setUp(self) -> None:
        self.out = io.StringIO()
        Log.setup("REST=DEBUG", self.out, journal=True)
        self.client = tbkd.app.test_client()

    def test_AA_version(self) -> None:
        "the version, and a read is only a DEBUG entry"
        response = self.client.get("/host/version")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.get_json(), Version._asdict())
        self.assertRegex(self.out.getvalue(), r"^<7>REST  GET /host/version -> 200 \(\d+ ms\)\n$")
        print(".A_VERSION")

    def test_AB_swagger(self) -> None:
        "Swagger describes this one path and no other"
        spec = self.client.get("/apispec_1.json").get_json()
        self.assertEqual(list(spec["paths"]), ["/host/version"])
        self.assertEqual(spec["info"]["version"], Version.text())
        self.assertEqual(self.client.get("/apidocs/").status_code, 200)
        print(".B_SWAGGER")

    def test_AC_refused(self) -> None:
        "an unknown path is 404, a wrong method 405 and, as it wants to change something, an INFO entry"
        self.assertEqual(self.client.get("/host/nothing").status_code, 404)
        self.assertEqual(self.client.post("/host/version").status_code, 405)
        self.assertIn("<7>REST  GET /host/nothing -> 404", self.out.getvalue())
        self.assertIn("<6>REST  POST /host/version -> 405", self.out.getvalue())
        print(".C_REFUSED")

    def test_AD_error(self) -> None:
        "an exception is a 500, the entry and the traceback are errors of the domain REST"
        with mock.patch.object(Version, "_asdict", side_effect=RuntimeError("broken")):
            self.assertEqual(self.client.get("/host/version").status_code, 500)
        lines = self.out.getvalue().splitlines()
        self.assertTrue(all(line.startswith("<3>REST  ") for line in lines), lines)
        self.assertIn("<3>REST  RuntimeError: broken", lines)
        self.assertIn("GET /host/version -> 500", lines[-1])
        print(".D_ERROR")

if __name__ == '__main__':
    unittest.main()
