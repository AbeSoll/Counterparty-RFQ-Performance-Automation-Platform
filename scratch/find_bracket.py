with open('web/app.js', 'r', encoding='utf-8') as f:
    code = f.read()

stack = []
line_num = 1
i = 0
n = len(code)
while i < n:
    ch = code[i]
    if ch == '\n':
        line_num += 1
    elif ch == '/' and i + 1 < n and code[i+1] == '/':
        while i < n and code[i] != '\n':
            i += 1
        line_num += 1
    elif ch == '/' and i + 1 < n and code[i+1] == '*':
        i += 2
        while i + 1 < n and not (code[i] == '*' and code[i+1] == '/'):
            if code[i] == '\n':
                line_num += 1
            i += 1
        i += 1
    elif ch in '"\'`':
        quote = ch
        i += 1
        while i < n and code[i] != quote:
            if code[i] == '\\':
                i += 1
            elif code[i] == '\n':
                line_num += 1
            i += 1
    elif ch in '{[(':
        stack.append((ch, line_num))
    elif ch in '}])':
        if not stack:
            print(f"Extra closing {ch} at line {line_num}")
        else:
            top, lnum = stack.pop()
            expected = {'{': '}', '[': ']', '(': ')'}[top]
            if ch != expected:
                print(f"Mismatched closing {ch} at line {line_num}, opened {top} at line {lnum}")
    i += 1

print(f"Remaining on stack: {len(stack)}")
for item in stack:
    print(item)
