import os.path
import pathlib
import stat
from unittest.mock import patch

import pytest


from boltons import fileutils
from boltons.fileutils import FilePerms, iter_find_files
from boltons.strutils import removeprefix


BOLTONS_PATH = os.path.dirname(os.path.abspath(fileutils.__file__))


def test_fileperms():
    up = FilePerms()
    up.other = ''
    up.user = 'xrw'
    up.group = 'rrrwx'
    try:
        up.other = 'nope'
    except ValueError:
        # correctly raised ValueError on invalid chars
        pass

    assert repr(up) == "FilePerms(user='rwx', group='rwx', other='')"
    assert up.user == 'rwx'
    assert oct(int(up)) == '0o770'

    assert int(FilePerms()) == 0


def test_atomicsaver_pathlike(tmp_path):
    dest = tmp_path / 'output.bin'
    with fileutils.AtomicSaver(dest) as f:
        f.write(b'pathlike works')
    assert dest.read_bytes() == b'pathlike works'


def test_atomicsaver_rejects_unknown_options(tmp_path):
    with pytest.raises(TypeError, match='unexpected kwargs'):
        fileutils.AtomicSaver(tmp_path / 'output', unknown=True)


def test_atomicsaver_preserves_destination_when_overwrite_disabled(tmp_path):
    dest = tmp_path / 'output'
    dest.write_bytes(b'original')
    saver = fileutils.AtomicSaver(dest, overwrite=False)
    with pytest.raises(FileExistsError):
        saver.setup()
    assert dest.read_bytes() == b'original'
    assert not os.path.exists(saver.part_path)


@pytest.mark.skipif(os.name == 'nt', reason='POSIX permission bits')
def test_atomicsaver_copies_destination_permissions(tmp_path):
    dest = tmp_path / 'output'
    dest.write_bytes(b'original')
    dest.chmod(0o640)
    with fileutils.AtomicSaver(dest) as stream:
        stream.write(b'replacement')
    assert dest.read_bytes() == b'replacement'
    assert stat.S_IMODE(dest.stat().st_mode) == 0o640


def test_atomicsaver_custom_part_file_in_text_mode(tmp_path):
    dest = tmp_path / 'output'
    saver = fileutils.AtomicSaver(dest, part_file='staging', text_mode=True)
    with saver as stream:
        stream.write('complete text')
        assert (tmp_path / 'staging').exists()
        assert not dest.exists()
    assert dest.read_text() == 'complete text'
    assert not (tmp_path / 'staging').exists()


def test_atomicsaver_overwrites_stale_part_file(tmp_path):
    dest = tmp_path / 'output'
    part = tmp_path / 'output.part'
    part.write_bytes(b'stale bytes must not survive')
    with fileutils.AtomicSaver(dest, overwrite_part=True) as stream:
        stream.write(b'new')
    assert dest.read_bytes() == b'new'
    assert not part.exists()


def test_atomicsaver_block_exception_removes_part(tmp_path):
    dest = tmp_path / 'output'
    dest.write_bytes(b'original')
    saver = fileutils.AtomicSaver(dest)
    with pytest.raises(RuntimeError, match='abort'):
        with saver as stream:
            stream.write(b'incomplete')
            raise RuntimeError('abort')
    assert stream.closed
    assert dest.read_bytes() == b'original'
    assert not os.path.exists(saver.part_path)


def test_atomicsaver_block_exception_keeps_recoverable_part(tmp_path):
    dest = tmp_path / 'output'
    saver = fileutils.AtomicSaver(dest, rm_part_on_exc=False)
    with pytest.raises(RuntimeError, match='abort'):
        with saver as stream:
            stream.write(b'recoverable')
            raise RuntimeError('abort')
    assert stream.closed
    assert not dest.exists()
    assert pathlib.Path(saver.part_path).read_bytes() == b'recoverable'


def test_atomicsaver_chmod_failure_closes_stream(tmp_path):
    saver = fileutils.AtomicSaver(tmp_path / 'output', file_perms=0o600)
    failure = OSError('chmod failed')
    with patch.object(fileutils.os, 'chmod', side_effect=failure) as chmod:
        with pytest.raises(OSError) as caught:
            saver.setup()
    assert caught.value is failure
    chmod.assert_called_once_with(saver.part_path, 0o600)
    assert saver.part_file.closed
    assert not os.path.exists(saver.dest_path)


def test_atomicsaver_rename_failure_preserves_destination(tmp_path):
    dest = tmp_path / 'output'
    dest.write_bytes(b'original')
    saver = fileutils.AtomicSaver(dest)
    failure = OSError('rename failed')
    with patch.object(fileutils, 'atomic_rename', side_effect=failure) as rename:
        with pytest.raises(OSError) as caught:
            with saver as stream:
                stream.write(b'replacement')
    assert caught.value is failure
    rename.assert_called_once_with(saver.part_path, saver.dest_path, overwrite=True)
    assert stream.closed
    assert dest.read_bytes() == b'original'
    assert not os.path.exists(saver.part_path)


def test_atomicsaver_cleanup_failure_does_not_mask_block_exception(tmp_path):
    saver = fileutils.AtomicSaver(tmp_path / 'output')
    failure = RuntimeError('original error')
    with patch.object(fileutils.os, 'unlink', side_effect=OSError('cleanup failed')):
        with pytest.raises(RuntimeError) as caught:
            with saver as stream:
                stream.write(b'incomplete')
                raise failure
    assert caught.value is failure
    assert stream.closed
    assert pathlib.Path(saver.part_path).read_bytes() == b'incomplete'
    assert not os.path.exists(saver.dest_path)


def test_iter_find_files_pathlike():
    boltons_path = pathlib.Path(BOLTONS_PATH)
    results = list(iter_find_files(boltons_path, patterns=['*.py']))
    basenames = [os.path.basename(p) for p in results]
    assert 'fileutils.py' in basenames


def test_iter_find_files():
    def _to_baseless_list(paths):
        return [removeprefix(p, BOLTONS_PATH).lstrip(os.path.sep) for p in paths]

    assert 'fileutils.py' in _to_baseless_list(iter_find_files(BOLTONS_PATH, patterns=['*.py']))

    boltons_parent = os.path.dirname(BOLTONS_PATH)
    assert 'fileutils.py' in _to_baseless_list(iter_find_files(boltons_parent, patterns=['*.py']))
    assert 'fileutils.py' not in _to_baseless_list(iter_find_files(boltons_parent, patterns=['*.py'], max_depth=0))


def test_rotate_file_no_rotation(tmp_path):
    file_path = tmp_path / 'test_file.txt'
    fileutils.rotate_file(file_path)
    assert not file_path.exists()


def test_rotate_file_one_rotation(tmp_path):
    file_path = tmp_path / 'test_file.txt'
    file_path.write_text('test content')
    assert file_path.exists()

    fileutils.rotate_file(file_path)
    assert not file_path.exists()
    assert (tmp_path / 'test_file.1.txt').exists()


def test_rotate_file_full_rotation(tmp_path):
    file_path = tmp_path / 'test_file.txt'
    file_path.write_text('test content 0')
    for i in range(1, 5):
        cur_path = tmp_path / f'test_file.{i}.txt'
        cur_path.write_text(f'test content {i}')
        assert cur_path.exists()

    fileutils.rotate_file(file_path, keep=5)
    assert not file_path.exists()

    for i in range(1, 5):
        cur_path = tmp_path / f'test_file.{i}.txt'
        assert cur_path.read_text() == f'test content {i-1}'

    assert not (tmp_path / 'test_file.5.txt').exists()

def test_rotate_file_full_rotation_no_ext(tmp_path):
    file_path = tmp_path / 'test_file'
    file_path.write_text('test content 0')
    for i in range(1, 5):
        cur_path = tmp_path / f'test_file.{i}'
        cur_path.write_text(f'test content {i}')
        assert cur_path.exists()

    fileutils.rotate_file(file_path, keep=5)
    assert not file_path.exists()

    for i in range(1, 5):
        cur_path = tmp_path / f'test_file.{i}'
        assert cur_path.read_text() == f'test content {i-1}'

    assert not (tmp_path / 'test_file.5').exists()

