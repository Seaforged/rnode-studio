"""The independent full-file check runs before USB confirmation or writes."""
import hashlib
from playwright.sync_api import expect
from test_session import page, simulate_usb, studio


def test_hardware_backup_digest_and_restore_check(page):
    simulate_usb(page)
    page.click('[data-adv-tab=eeprom]')
    with page.expect_download() as download:
        page.click('#btn-eeprom-backup')
    raw=download.value.path().read_bytes()
    assert len(raw)==200
    expect(page.locator('#backup-digest')).to_contain_text(hashlib.sha256(raw).hexdigest())
    # Mock a non-empty signature for a USB-format file. Change a settings byte
    # outside the legacy header check and require refusal before confirmation.
    data=bytearray(raw)
    data[27]=1
    digest=hashlib.sha256(data).hexdigest()
    page.fill('#backup-expected',digest)
    data[187]^=1
    page.evaluate("deviceTrace.length=0")
    page.set_input_files('#inp-eeprom-restore',{'name':'saved.bin','mimeType':'application/octet-stream','buffer':bytes(data)})
    expect(page.locator('#toast-stack')).to_contain_text('Backup SHA-256 mismatch')
    assert not page.is_visible('#modal-confirm')
    assert page.evaluate("!deviceTrace.length")
    data[187]^=1
    page.set_input_files('#inp-eeprom-restore',{'name':'saved.bin','mimeType':'application/octet-stream','buffer':bytes(data)})
    expect(page.locator('#modal-confirm')).to_be_visible()
    assert page.evaluate("!deviceTrace.length")
    page.keyboard.press('Escape')
    page.evaluate("changeSession({type:'none'})")
    expect(page.locator('#backup-digest')).to_be_empty()
    expect(page.locator('#backup-expected')).to_have_value('')
