"""Package an already signed collector cycle for the administrator's file picker."""
import argparse
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile


def pack_collection(cycle: Path, destination: Path):
    roles = ('season_fixtures', 'season_results_csv', 'historical_completions', 'coverage_gap')
    limit = 8 * 1024 * 1024
    total = 0
    buffer = BytesIO()
    with ZipFile(buffer, 'w', compression=ZIP_DEFLATED) as package:
        if (cycle/'results-coverage.json').is_file():
            data = (cycle/'results-coverage.json').read_bytes()
            total += len(data)
            package.writestr('results-coverage.json', data)
        for role in roles:
            for name in ('capture.json', 'proof.json', 'response.raw'):
                member = Path('captures', role, name)
                with (cycle / member).open('rb') as stream:
                    data = stream.read(limit - total + 1)
                total += len(data)
                if total > limit or not data:
                    raise ValueError('Invalid signed collection size')
                package.writestr(member.as_posix(), data)
    if buffer.tell() > limit:
        raise ValueError('Signed collection ZIP exceeds 8 MiB')
    with destination.open('xb') as output:
        output.write(buffer.getbuffer())


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('cycle', type=Path, help='Existing signed cycle directory containing captures/')
    parser.add_argument('destination', type=Path, help='New .zip file for Import signed collection')
    args = parser.parse_args()
    pack_collection(args.cycle, args.destination)
