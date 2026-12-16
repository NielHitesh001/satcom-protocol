# GUI Earth assets

These bundled equirectangular textures are local, offline assets. Each has been
resized to 2048 × 1024 and encoded as optimized JPEG quality 84; the GUI samples
them onto a Plotly sphere. They are historical composites, not real-time imagery.

| File | Source and credit | License / changes |
|---|---|---|
| `earth_blue_marble.jpg` | [NASA/Goddard Space Flight Center Scientific Visualization Studio, Blue Marble Next Generation](https://svs.gsfc.nasa.gov/2915). Data courtesy of Reto Stockli (NASA/GSFC) and NASA Earth Observatory. | NASA-produced public-domain imagery. Resized from NASA's 2048 × 1024 Blue Marble PNG and converted to JPEG. |
| `earth_black_marble_2016.jpg` | [NASA Earth Observatory, Black Marble 2016 Color, global 0.1° map](https://science.nasa.gov/earth/earth-observatory/earth-at-night/maps/). Credit: NASA Earth Observatory images by Joshua Stevens, using Suomi NPP VIIRS data from Miguel Román, NASA GSFC. | NASA-produced public-domain imagery. Resized from 3600 × 1800 JPEG and converted to optimized JPEG. |

The app does not make an endorsement claim for NASA. The generated shaded sphere
remains available as the fallback if Pillow or either texture is unavailable.
