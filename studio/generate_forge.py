"""Render the import-free Claude Workflow from the portable JavaScript loop."""
from pathlib import Path

STUDIO = Path(__file__).resolve().parent
WORKFLOW = STUDIO.parent / '.claude/workflows/implementation-loop.js'


def render():
    declarations = (STUDIO / 'forge_loop.mjs').read_text().split('export async function runLoop(', 1)[0]
    lines = declarations.rstrip('\n').split('\n')
    while lines and (lines[-1].lstrip().startswith('//') or not lines[-1].strip()):
        lines.pop()
    declarations = '\n'.join(lines) + '\n\n'
    return ('// Generated from studio/forge_loop.mjs by studio/generate_forge.py.\n' + declarations
            + "throw Error('Use /forge or run_phase.py forge to run the writer and editor on opposite runtimes.')\n")


if __name__ == '__main__':
    WORKFLOW.write_text(render())
