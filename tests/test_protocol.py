import pytest

from lmarker.labels import load_labels
from lmarker.protocol import Label, ProtocolError, Settings, encode_job, split_jobs


def test_header_and_trailer():
    job = encode_job([Label("AB")], Settings())
    assert job[0] == 0x02 and job[1] == ord("A")
    assert int.from_bytes(job[2:4], "big") == len(job)
    assert job[-1] == ord("E")
    assert job[4] == 1  # copies
    assert job[5] == ord("L")  # split line (app default)
    assert job[6] == 5  # density
    assert job[8] == 0  # centered
    assert int.from_bytes(job[9:11], "big") == 384  # 300B horizontal offset
    assert job[11] == 20 and job[12] == 30


def test_density_above_nine_gets_offset():
    assert encode_job([Label("A")], Settings(density=10))[6] == 17
    assert encode_job([Label("A")], Settings(density=9))[6] == 9


def test_item_layout_single_line():
    job = encode_job([Label("AB", text_size=3)], Settings(media="LAB", size="12"))
    item = job[13:-1]
    assert item[:7] == bytes([0, 0, 0, 0, 0, 0, 0])  # no serial, one line
    assert item[10] == 1  # automatic length
    assert item[12] == 0  # no Chinese
    assert item[13] == ord("N")
    assert item[14:17] == b"LAB"
    assert item[18:22] == b"Au\x00\x00"
    assert item[22] == ord("1")  # 12 mm tape
    assert item[-2:] == b"AB"
    assert item[-3] == 0  # separator before content
    # tail after the length byte: 4 option bytes, 4 repeat digits, 0, 3 + 0 + 3 + 0, 2 text bytes
    assert item[len(item) - 20] == 2


def test_two_lines_use_1a_separator():
    job = encode_job([Label("AB", "CD")], Settings())
    assert job.endswith(b"AB\x1aCDE")


def test_chinese_is_gbk_and_counted():
    job = encode_job([Label("中")], Settings())
    assert "中".encode("gbk") in job
    item = job[13:-1]
    assert item[12] == 1


def test_fixed_length_and_repeat():
    job = encode_job([Label("A", length_mm=40, repeat=7)], Settings())
    item = job[13:-1]
    assert item[10] == 0
    assert item[18:22] == b"40\x00\x00"
    assert b"0007" in item
    assert (40 * 12).to_bytes(2, "big") in item


def test_serial_mark():
    lb = Label("Q①", serial="num", serial_start=1, serial_end=5)
    job = encode_job([lb], Settings())
    assert b"Q\x12" in job
    assert job.count(b"1\x00\x00\x005\x00\x00\x00") == 1


def test_serial_without_mark_fails():
    with pytest.raises(ProtocolError):
        encode_job([Label("Q", serial="num")], Settings())


def test_bad_values():
    with pytest.raises(ProtocolError):
        encode_job([Label("A", text_size=9)], Settings())
    with pytest.raises(ProtocolError):
        encode_job([Label("A")], Settings(size="7"))
    with pytest.raises(ProtocolError):
        encode_job([], Settings())


def test_load_text_and_csv(tmp_path):
    t = tmp_path / "a.txt"
    t.write_text("# note\nOne | Two\nThree\n")
    assert [(x.line1, x.line2) for x in load_labels(t)] == [("One", "Two"), ("Three", "")]
    c = tmp_path / "a.csv"
    c.write_text("line1,line2,repeat\nA,B,3\nC,,\n", encoding="utf-8")
    labels = load_labels(c)
    assert labels[0].repeat == 3 and labels[1].repeat == 1


def test_load_defaults(tmp_path):
    t = tmp_path / "a.txt"
    t.write_text("One\n")
    assert load_labels(t, {"length_mm": 40})[0].length_mm == 40
    c = tmp_path / "a.csv"
    c.write_text("line1,length_mm\nA,\nB,25\n", encoding="utf-8")
    labels = load_labels(c, {"length_mm": 40, "text_size": 2})
    assert [x.length_mm for x in labels] == [40, 25]
    assert labels[0].text_size == 2


def test_split_jobs_limit_and_order():
    labels = [Label(f"Z{i:03d}Z") for i in range(1, 401)]
    jobs = split_jobs(labels, Settings(), max_bytes=10000)
    assert len(jobs) > 1
    assert all(len(j) <= 10000 and j[-1] == ord("E") for j in jobs)
    # every job has a correct length field, and no label is lost or duplicated
    assert all(int.from_bytes(j[2:4], "big") == len(j) for j in jobs)
    joined = b"".join(jobs)
    assert [joined.count(f"Z{i:03d}Z".encode()) for i in range(1, 401)] == [1] * 400
    assert len(split_jobs(labels, Settings(), max_bytes=0)) == 1


def test_split_jobs_small_job_stays_one():
    assert len(split_jobs([Label("A"), Label("B")])) == 1


def test_split_jobs_label_too_large():
    with pytest.raises(ProtocolError):
        split_jobs([Label("A" * 200)], Settings(), max_bytes=100)


def test_calibration_ranges():
    for bad in (Settings(length_adjust=21), Settings(up_down=3.5), Settings(cut_offset=-1)):
        with pytest.raises(ProtocolError):
            encode_job([Label("A")], bad)
    job = encode_job([Label("A")], Settings(length_adjust=-10, up_down=1.5, cut_offset=264))
    assert job[11] == 10 and job[12] == 45
    assert int.from_bytes(job[9:11], "big") == 264


def test_text_rules_follow_the_vendor_app():
    ok = "CTR.RUN+ \u4e2d\u6587 a~z {}|"
    assert encode_job([Label(ok)], Settings())
    for bad, word in (
        ("A\uff0bB", "half-width form '\\+'"),
        ("A\u3000B", "normal space"),
        ("a`b", "does not allow"),
        ("\u611b", "GB2312"),
        ("\u3002", "does not allow"),
    ):
        with pytest.raises(ProtocolError, match=word) as e:
            encode_job([Label(bad)], Settings())
        assert "label" in str(e.value)
    # --unsafe-text lets the character through, as GBK
    job = encode_job([Label("CTR\uff0b")], Settings(strict_text=False))
    assert "\uff0b".encode("gbk") in job
