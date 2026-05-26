import sys

FILEPATH = (
    r'C:\Users\Ye-Lab\labrad_tools\pico\clients'
    r'\cavity_clock_clients\nicegui_cavity_clock.py'
)
NEW_CODE_PATH = r'C:\Users\Ye-Lab\labrad_tools\_new_page_code.py'

with open(FILEPATH, 'r', encoding='utf-8') as f:
    content = f.read()

with open(NEW_CODE_PATH, 'r', encoding='utf-8') as f:
    new_code = f.read()

OLD_START = '    # (placeholder to mark end of topbar section)'
OLD_END   = ("    ui.run_javascript("
             "_page_theme_js(state.layout_config.get('theme', 'custom')))")

start = content.find(OLD_START)
end   = content.find(OLD_END)

if start == -1:
    sys.exit('ERROR: OLD_START marker not found')
if end == -1:
    sys.exit('ERROR: OLD_END marker not found')

end_pos = end + len(OLD_END)

new_content = content[:start] + new_code + content[end_pos:]

with open(FILEPATH, 'w', encoding='utf-8') as f:
    f.write(new_content)

print('Done. Replaced {} chars with {} chars.'.format(
    end_pos - start, len(new_code)))
