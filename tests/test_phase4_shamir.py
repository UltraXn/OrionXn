import unittest

from deadman_sentinel import deadman_sentinel, shamir_engine


class TestPhase4Shamir(unittest.TestCase):
    def test_shamir_split_and_combine(self):
        secret_message = "SSH_ROOT_KEY_ED25519:AAAA_CRYSTALTIDES_SUPER_SECRET_TOKEN_2026"
        shares = deadman_sentinel.split_contingency_secret(secret_message, n=5, k=2)
        self.assertEqual(len(shares), 5)

        # Reconstruir usando fragmentos #1 y #3 (k=2)
        recovered_2 = deadman_sentinel.reconstruct_contingency_secret([shares[0], shares[2]])
        self.assertEqual(recovered_2, secret_message)

        # Reconstruir usando fragmentos #2, #4 y #5 (k=3)
        recovered_3 = deadman_sentinel.reconstruct_contingency_secret([shares[1], shares[3], shares[4]])
        self.assertEqual(recovered_3, secret_message)

    def test_shamir_threshold_requirement(self):
        secret = b"TestSecret123"
        shares = shamir_engine.split(secret, n=4, k=3)

        # Con solo 1 fragmento debe fallar
        with self.assertRaises(ValueError):
            shamir_engine.combine([shares[0]])

        # Con 3 fragmentos debe reconstruir
        recovered = shamir_engine.combine([shares[0], shares[1], shares[2]])
        self.assertEqual(recovered, secret)


if __name__ == "__main__":
    unittest.main()
