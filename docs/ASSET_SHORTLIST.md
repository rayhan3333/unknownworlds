# Candidate assets for more base worlds

Scouted on 2026-12-02, but not downloaded yet. All are commercial-OK (CC0 or CC-BY). Sketchfab downloads need a
free login, Quaternius packs are on a public Google Drive, and OpenGameArt needs no login. Sketchfab pages are
`https://sketchfab.com/3d-models/<uid>`.

| Use | Name | Author | Source | License | Notes |
|---|---|---|---|---|---|
| **In use** | Polygonal Alien Cave Nature Asset Package | Aligned Games | db7fe0becd974b158ff0b8a3013b7c69 | CC-BY | Default base world (`alien_cave`) |
| Base world | Free Demo Of Low Poly Space Alien Worlds | moldydoldy | 453b99af8aba4beab74daef4941ee4dd | CC-BY | Small flat-shaded pastel alien scene, 13k faces |
| Base world | Space exploration [WLP #8] | shapernode | 91964c1ce1a34c3985b6257441efa500 | CC-BY | Planet-surface diorama, 29k faces |
| Base world | Alien World Explorer | sharonkunne | f73af15ccc2849098df32f48133cba9b | CC-BY | Textured alien environment, 72k faces |
| Base world | VR Alien Forest | FDU_oficial | a82890cdeb9f4032aba416547711a3d2 | CC-BY | Full alien forest scene, 31k faces |
| Base world | Whimsical Cartoon Space Land | SkillArtist | ff626130bea14e5aa6a473286247723e | CC-BY | Floating-island world, 52k faces |
| Kit | Ultimate Space Kit | Quaternius | quaternius.com/packs/ultimatespacekit.html | CC0 | 92 models, glTF |
| **In use** | Stylized Nature MegaKit | Quaternius | quaternius.com/packs/stylizednaturemegakit.html | CC0 | Free Standard version (68 models) dresses the meadow planets |
| Flora | Mushroom tree | mrrobot | a91dca72963242739dd3cc2e60637869 | CC-BY | Hero alien tree, 5.7k faces |
| Flora | Modular Alien Vines | krauchankavarvara | a7ef42f0462e4dac81a9d11ec5320948 | CC-BY | 2.7k faces |
| Flora | Low poly glowing mushroom | anyaachan | e12492fa249541ff9095b42c0b7545bb | CC-BY | Emissive mushrooms |
| Rocks | Magic crystals | enn_shtyka | f20b3376ef9a4dff8ad27f1402087c52 | CC-BY | 786 faces |
| Rocks | Free Pack - Rocks Stylized | polyone | 7c60b4d1b8ab4187965f30c5e0212fc0 | CC-BY | 11 smooth stylized rocks |
| Sky | Fantasy Sky Background | han | 15c79bb2fc1147128039fe4ff90fd5a0 | CC-BY | Painted sky dome with clouds |
| Sky | Stylized Clouds Pack Vol 09 | polyone | d9c1ff67f80841c6b1d8229dca5495a5 | CC-BY | 16 chunky low-poly clouds |
| Sky | clouds skybox 1 | Luke.RUSTLTD | opengameart.org/content/clouds-skybox-1 | CC0 | Cubemap; tint in the sky shader |

Excluded because of their licenses: "Stylized Low Poly Sci-Fi Buildings" (BY-NC) and "Lowpoly Steppe Cliffs" (BY-ND).

To add a base world, put the glTF under `godot/assets/worlds/<name>/`, run
`python tools/bake_base.py godot/assets/worlds/<name> unknownworlds/bases/<name>.json`, and pass `--base <name>`.
The bake treats nodes named `ground*`, `cliff*` and `cave*` as terrain and `ground*` as the walkable floor.
Other scenes may need those name patterns adjusted.
