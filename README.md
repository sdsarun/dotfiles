# config

# Install
```
git clone https://github.com/sdsarun/dotfiles.git ~/.dotverse
```
```
git clone git@github.com:sdsarun/dotfiles.git ~/.dotverse
```
## Symlink
To create a symlink
```
ln -s [Source_File_Path] [Symbolic_Link_Path]
// or
ln -s [Source_Directory_Path] [Symbolic_Link_Destination_Path]
```

## Install picker
Run the installer to choose configurations interactively:
```
./install.sh
```

Each row says what Enter will do to it.

| Key | Action |
| --- | --- |
| `↑` `↓` or `j` `k` | move |
| `space` | select or deselect |
| `a` | select all or none |
| `m` | switch between install and unlink |
| `enter` | apply |
| `q`, `esc` or `ctrl-c` | cancel, nothing changes |

The letter keys also work with a Thai keyboard layout.

Installing never deletes or replaces a real file or folder. If one is in the
way, it is kept and reported; move or delete it and run the installer again. A
symlink that points somewhere else is replaced. Unlinking only removes symlinks
to this repository's files.

To apply to every config without the picker:
```
./install.sh --yes
./install.sh --unlink --yes
```

After changing `install.sh`, run its tests. They use a temporary home folder and
no network:
```
python3 test.py
```

# CLI Packages
- lazygit
- lazydocker
- bat
- bpytop
- exa
- duf
- httpie
- tre
- gping
- dua-cli
