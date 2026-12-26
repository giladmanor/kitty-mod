# The preview window, for working on the look. The wallpaper itself is built by scripts/live.py.
viewer: viewer.m spiral.c spiral.h
	clang -Os -Wall -Wextra -Wno-unused-parameter -fobjc-arc viewer.m spiral.c -o $@ -framework Cocoa -framework QuartzCore -framework IOSurface

run: viewer
	./viewer
