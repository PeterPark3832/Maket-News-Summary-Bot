"""시황 봇. 평일 아침에는 간밤 미국 장, 오후에는 국내 마감을 텔레그램으로 보낸다. 쓰는 법은 README.md 참고."""
import sys

if sys.version_info < (3, 8):
    sys.exit("파이썬 3.8 이상이 필요합니다. 지금 버전: %s" % sys.version.split()[0])

from marketbot.app import main  # noqa: E402

if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
