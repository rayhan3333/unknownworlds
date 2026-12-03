# Asset credits

Godot loads these at runtime (no editor import step).

| Folder | Source | License |
|---|---|---|
| `nature/` | [Nature Kit](https://kenney.nl/assets/nature-kit) by Kenney | CC0 (see `nature/License.txt`) |
| `space/` | [Space Kit](https://kenney.nl/assets/space-kit) by Kenney | CC0 (see `space/License.txt`) |
| `worlds/alien_cave/` | "[Polygonal Alien Cave Nature Asset Package](https://sketchfab.com/3d-models/polygonal-alien-cave-nature-asset-package-db7fe0becd974b158ff0b8a3013b7c69)" by [Aligned Games](https://sketchfab.com/Johannesnienaber) | [CC-BY-4.0](http://creativecommons.org/licenses/by/4.0/) (see `worlds/alien_cave/license.txt`) |
| `meadow/` | [Stylized Nature MegaKit](https://quaternius.com/packs/stylizednaturemegakit.html) (free Standard version) by Quaternius | CC0 (see `meadow/License.txt`) |
| `clouds/` | Low-poly clouds by [Quaternius](https://quaternius.com), via [Poly Pizza](https://poly.pizza/u/Quaternius) | CC0 / public domain |

The default meadow planets use the MegaKit models, recoloured per world in `shaders/prop.gdshader`
(textures were downscaled and normal maps dropped). The Alien Cave scene (`--base alien_cave`) is used
unmodified apart from hiding plants that would overlap an object; `tools/bake_base.py` turns it into the
heightfield in `unknownworlds/bases/`. The objects the agent experiments on are built in code
(`_make_mesh` in `main.gd`). Only the models the generator uses
are included. `.gdignore` keeps the editor from importing them, because
`main.gd` reads them directly with `GLTFDocument`.
