import unittest
from dataclasses import asdict

from app.errors import ShopError
from app.inventory.formats import DEFAULT_PRODUCT_FORMAT, render_accounts
from app.inventory.models import InventoryAccount
from app.inventory.txt import MAX_IMPORT_ACCOUNTS, MAX_TXT_BYTES, parse_inventory

HOTMAIL_FORMAT = 'Email|Password|RefreshToken|ClientId|EmailRecovery|PasswordRecovery'


class TxtInventoryTests(unittest.TestCase):
    def test_product_format_maps_fields_and_null_recovery_roundtrips(self):
        raw = b'mail@example.com| pass,word |refresh|client|recovery@example.com|\n'
        accounts = parse_inventory(raw, HOTMAIL_FORMAT)
        self.assertEqual(
            accounts,
            [
                InventoryAccount(
                    email='mail@example.com',
                    password=' pass,word ',
                    refresh_token='refresh',
                    client_id='client',
                    email_recovery='recovery@example.com',
                    recovery_password=None,
                )
            ],
        )
        self.assertEqual(
            render_accounts(HOTMAIL_FORMAT, [asdict(account) for account in accounts]), raw
        )

    def test_full_default_format_preserves_quotes_commas_spaces_and_zeros(self):
        account = InventoryAccount(
            'user1',
            ' pass,"word ',
            '001234',
            'mail@example.com',
            ' email pw ',
            'refresh,token',
            'client',
            'recovery@example.com',
            ' recovery pw ',
        )
        raw = render_accounts(DEFAULT_PRODUCT_FORMAT, [asdict(account)])
        self.assertEqual(parse_inventory(raw), [account])

    def test_bom_crlf_blank_lines_and_field_order(self):
        raw = ('\ufeff\r\n refresh | mail@example.com | pw |\r\n\r\n').encode('utf-8')
        accounts = parse_inventory(raw, 'RefreshToken|Email|Password|PasswordRecovery')
        self.assertEqual(
            accounts,
            [
                InventoryAccount(
                    email='mail@example.com',
                    password=' pw ',
                    refresh_token=' refresh ',
                    recovery_password=None,
                )
            ],
        )

    def test_aliases_and_minimal_formats(self):
        self.assertEqual(
            parse_inventory(b' user | pw \n', 'ID|PASS'),
            [InventoryAccount(username='user', password=' pw ', recovery_password=None)],
        )
        self.assertEqual(
            parse_inventory(b'mail@example.com\n', 'Email')[0].email, 'mail@example.com'
        )

    def test_wrong_field_counts_empty_and_invalid_encoding_rejected(self):
        for content in (
            b'',
            b'\n  \n',
            b'mail|pw\n',
            b'mail|pw|token|client|recovery\n',
            b'mail|pw|token|client|recovery||\n',
            b'\xff\xfe',
        ):
            with self.subTest(content=content), self.assertRaises(ShopError):
                parse_inventory(content, HOTMAIL_FORMAT)

    def test_no_header_or_invalid_format_can_be_imported_as_account(self):
        with self.assertRaises(ShopError):
            parse_inventory((HOTMAIL_FORMAT + '\n').encode(), HOTMAIL_FORMAT)
        for format in ('Password|RefreshToken', 'Email|Unknown', 'Email|email', ''):
            with self.subTest(format=format), self.assertRaises(ShopError):
                parse_inventory(b'mail|pw\n', format)

    def test_error_line_number_without_exposing_credentials(self):
        for content in (
            b'ok@example.com|pw\n|SECRET_PASSWORD\n',
            b'ok@example.com|pw\nmail@example.com|SECRET_PASSWORD\x00\n',
            b'ok@example.com|pw\nmail@example.com|SECRET_PASSWORD\rbroken\n',
            b'ok@example.com|pw\nmail@example.com|' + b'x' * 4001,
        ):
            with self.subTest(content=content[:10]), self.assertRaises(ShopError) as error:
                parse_inventory(content, 'Email|Password')
            self.assertIn('Dòng 2:', str(error.exception))
            self.assertNotIn('SECRET_PASSWORD', str(error.exception))

    def test_size_and_account_count_limits(self):
        with self.assertRaises(ShopError):
            parse_inventory(b'x' * (MAX_TXT_BYTES + 1), 'Email')
        self.assertEqual(
            len(parse_inventory(b'mail@example.com\n' * MAX_IMPORT_ACCOUNTS, 'Email')),
            MAX_IMPORT_ACCOUNTS,
        )
        with self.assertRaises(ShopError):
            parse_inventory(b'mail@example.com\n' * (MAX_IMPORT_ACCOUNTS + 1), 'Email')
