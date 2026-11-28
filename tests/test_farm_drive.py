"""Drive interface contract + the in-memory FakeDrive used to test the runner.

No real Google here. The FakeDrive is backed by REAL local files so the engine can
process downloads and we can verify uploaded bytes round-trip.
"""
import hashlib
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest

from variant_maker.farm import drive as d
from variant_maker.farm.config import AuthConfig
from farm_fakes import FakeDrive


def _write(path, data=b"hello-video"):
    path.write_bytes(data)
    return str(path)


# ---- DriveFile / primitives -------------------------------------------------

def test_drivefile_is_folder_by_mime():
    f = d.DriveFile(id="x", name="clip.mp4", mime_type="video/mp4", md5="abc")
    folder = d.DriveFile(id="y", name="out", mime_type=d.FOLDER_MIME, md5=None)
    assert f.is_folder is False
    assert folder.is_folder is True


def test_is_video_file_skips_folders_and_docs():
    folder = d.DriveFile(id="y", name="out", mime_type=d.FOLDER_MIME)
    doc = d.DriveFile(id="d", name="notes.txt", mime_type="text/plain")
    pdf = d.DriveFile(id="p", name="brief.pdf", mime_type="application/pdf")
    assert d.is_video_file(folder) is False
    assert d.is_video_file(doc) is False
    assert d.is_video_file(pdf) is False


def test_is_video_file_accepts_mime_or_extension():
    mp4 = d.DriveFile(id="a", name="clip.mp4", mime_type="video/mp4")
    mov = d.DriveFile(id="b", name="clip.mov", mime_type="application/octet-stream")
    named = d.DriveFile(id="c", name="reel.webm", mime_type="")
    assert d.is_video_file(mp4) is True
    assert d.is_video_file(mov) is True
    assert d.is_video_file(named) is True


# ---- FakeDrive behaves like Drive ------------------------------------------

def test_list_files_returns_children_of_folder(tmp_path):
    fake = FakeDrive()
    root = fake.make_folder("inbox")
    other = fake.make_folder("elsewhere")
    fake.put_file("a.mp4", _write(tmp_path / "a.mp4"), parent=root)
    fake.put_file("b.mp4", _write(tmp_path / "b.mp4"), parent=other)

    names = {f.name for f in fake.list_files(root)}
    assert names == {"a.mp4"}


def test_list_files_includes_md5_of_content(tmp_path):
    fake = FakeDrive()
    root = fake.make_folder("inbox")
    payload = b"some-bytes"
    fake.put_file("a.mp4", _write(tmp_path / "a.mp4", payload), parent=root)

    f = fake.list_files(root)[0]
    assert f.md5 == hashlib.md5(payload).hexdigest()
    assert f.is_folder is False


def test_download_round_trips_bytes(tmp_path):
    fake = FakeDrive()
    root = fake.make_folder("inbox")
    payload = b"\x00\x01real-video-bytes\xff"
    fid = fake.put_file("a.mp4", _write(tmp_path / "a.mp4", payload), parent=root)

    dest = tmp_path / "downloaded.mp4"
    fake.download(fid, str(dest))
    assert dest.read_bytes() == payload


def test_create_folder_then_listed_under_parent(tmp_path):
    fake = FakeDrive()
    root = fake.make_folder("client-out")
    sub = fake.create_folder("clip__deadbeef", root)

    children = fake.list_files(root)
    assert any(c.id == sub and c.is_folder for c in children)


def test_find_folder_returns_existing_or_none(tmp_path):
    fake = FakeDrive()
    root = fake.make_folder("client-out")
    sub = fake.create_folder("clip__deadbeef", root)

    assert fake.find_folder("clip__deadbeef", root) == sub
    assert fake.find_folder("missing", root) is None


def test_upload_then_download_round_trips(tmp_path):
    fake = FakeDrive()
    out = fake.make_folder("out")
    payload = b"variant-output-bytes"
    src = _write(tmp_path / "v01.mp4", payload)

    fid = fake.upload(src, out, name="v01.mp4")
    listed = fake.list_files(out)
    assert [f.name for f in listed] == ["v01.mp4"]

    back = tmp_path / "back.mp4"
    fake.download(fid, str(back))
    assert back.read_bytes() == payload


def test_fake_is_a_drive_client():
    assert isinstance(FakeDrive(), d.DriveClient)


# ---- GoogleDrive pure helpers (no live API) --------------------------------

def test_google_maps_resource_to_drivefile():
    res = {"id": "1Ab", "name": "clip.mp4", "mimeType": "video/mp4", "md5Checksum": "deadbeef"}
    f = d._to_drive_file(res)
    assert f == d.DriveFile(id="1Ab", name="clip.mp4", mime_type="video/mp4", md5="deadbeef")


def test_google_maps_folder_without_md5():
    res = {"id": "1Ab", "name": "out", "mimeType": d.FOLDER_MIME}
    f = d._to_drive_file(res)
    assert f.is_folder is True and f.md5 is None


def test_google_list_query_scopes_to_parent_and_untrashed():
    q = d._list_query("1ParentXyz")
    assert "'1ParentXyz' in parents" in q
    assert "trashed = false" in q


# ---- auth method selection (service account vs OAuth) -----------------------

def test_from_auth_selects_oauth():
    g = d.GoogleDrive.from_auth(AuthConfig(oauth_token="tok.json"))
    assert g.auth_method == "oauth"


def test_from_auth_selects_service_account():
    g = d.GoogleDrive.from_auth(AuthConfig(service_account_json="sa.json"))
    assert g.auth_method == "service_account"


def test_build_service_requires_some_credential():
    g = d.GoogleDrive()  # no creds, no injected service
    with pytest.raises(ValueError, match="oauth_token|service_account"):
        _ = g.service


def test_get_file_returns_metadata(tmp_path):
    fake = FakeDrive()
    root = fake.make_folder("root")
    fid = fake.put_file("a.mp4", _write(tmp_path / "a.mp4"), parent=root)
    meta = fake.get_file(fid)
    assert meta.id == fid and meta.name == "a.mp4" and not meta.is_folder
    assert fake.get_file(root).is_folder


def test_trash_removes_from_list(tmp_path):
    fake = FakeDrive()
    root = fake.make_folder("root")
    fid = fake.upload(_write(tmp_path / "m.txt", b"x"), root, name="marker.txt")
    assert any(f.id == fid for f in fake.list_files(root))
    fake.trash(fid)
    assert all(f.id != fid for f in fake.list_files(root))


def test_drive_client_requires_get_file_and_trash():
    assert hasattr(d.DriveClient, "get_file")
    assert hasattr(d.DriveClient, "trash")


def test_google_drive_does_not_share_real_service_between_threads(monkeypatch):
    drive = d.GoogleDrive(oauth_token="unused.json")
    monkeypatch.setattr(drive, "_build_service", object)
    both_started = Barrier(2, timeout=5)

    def use_service():
        service = drive.service
        both_started.wait()
        assert drive.service is service
        return service

    main_service = drive.service
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(use_service)
        second = pool.submit(use_service)
        results = (first.result(timeout=10), second.result(timeout=10))
    assert results[0] is not results[1]
    assert all(service is not main_service for service in results)
    assert drive.service is main_service


def test_google_drive_resource_uses_bounded_http_transport():
    pytest.importorskip("googleapiclient")
    from google.oauth2.credentials import Credentials

    drive = d.GoogleDrive._build_resource(Credentials(token="unit-test-unused"))
    try:
        assert drive._http.http.timeout == d.DRIVE_HTTP_TIMEOUT_S
    finally:
        drive.close()
