import tempfile, unittest
from pathlib import Path
from ares.repositories.sqlite_repository import SQLiteRepository
from ares.identity import DestinationResolver
ROOT=Path(__file__).resolve().parents[1]

class DestinationIdentityTests(unittest.TestCase):
    def test_provider_id_and_airport_alias_resolve_same_destination(self):
        with tempfile.TemporaryDirectory() as td:
            repo=SQLiteRepository(Path(td)/'x.db',ROOT/'schema.sql')
            resolver=DestinationResolver(repo)
            a=resolver.resolve('Kuala Lumpur','Malaysia',provider='google_travel_explore',external_id='/m/kl',airport_code='KUL',source='explore')
            b=resolver.resolve('Kuala Lumpur','Malaysia',airport_code='KUL',source='flight')
            c=resolver.resolve('Kuala Lumpur','Malaysia',source='hotel')
            self.assertEqual(a['destination_id'],b['destination_id'])
            self.assertEqual(a['destination_id'],c['destination_id'])
            self.assertEqual(repo.counts()['destination'],1)
            self.assertEqual(repo.counts()['destination_external_id'],1)

    def test_ambiguous_alias_is_queued_not_merged(self):
        with tempfile.TemporaryDirectory() as td:
            repo=SQLiteRepository(Path(td)/'x.db',ROOT/'schema.sql')
            resolver=DestinationResolver(repo)
            a=resolver.resolve('Springfield','United States',source='seed_a')
            with repo.transaction() as conn:
                conn.execute("INSERT INTO destination(id,canonical_name,country_name,created_at,updated_at) VALUES('dst_second','Springfield','United States','x','x')")
                conn.execute("INSERT INTO destination_alias VALUES('alias_second','dst_second','Springfield','springfield','United States','seed_b','x')")
            c=resolver.resolve('Springfield','United States',source='incoming')
            self.assertEqual(c['resolution'],'ambiguous')
            self.assertIsNone(c['destination_id'])
            self.assertEqual(repo.counts()['destination_identity_review'],1)

if __name__=='__main__': unittest.main()
