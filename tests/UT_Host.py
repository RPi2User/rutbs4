import json
import unittest

# Module imports
from backend.Version import Version

try:
    from backend.Host import Host
    from backend.Response import Response
except ImportError as ex:       # flask is not installed here
    Host = None
    IMPORT_ERROR: str = str(ex)


@unittest.skipIf(Host is None, "Host needs flask")
class UT_Host(unittest.TestCase):

    def test_AA_version(self) -> None:
        "the answer is a Response with the version as JSON, and the host keeps it"
        host = Host()
        self.assertEqual(host.response.status_code, 0)
        response = host.version()
        self.assertIsInstance(response, Response)
        self.assertEqual((response.status_code, response.mimetype), (200, "application/json"))
        self.assertEqual(json.loads(response.get_data(as_text=True)), Version._asdict())
        self.assertIs(host.response, response)
        print(".A_VERSION")

    def test_AB_asdict(self) -> None:
        "`__str__` is the JSON of `_asdict()`, for the host and its response"
        host = Host()
        host.version()
        self.assertEqual(host.response._asdict(),
                         {"response_body": json.dumps(Version._asdict()), "mimetype": "application/json", "status_code": 200})
        for obj in (host, host.response):
            self.assertEqual(str(obj), json.dumps(obj._asdict(), indent=2))
        print(".B_ASDICT")

if __name__ == '__main__':
    unittest.main()
