// Stand-in for gfxstream's features.h. Its FeatureSet layout changes between releases, so
// gfx_shim.cc never sees it: the shipped library builds and fills its own FeatureSet.
#pragma once
namespace gfxstream::host { struct FeatureSet; }
