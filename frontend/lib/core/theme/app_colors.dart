import 'package:flutter/material.dart';

/// The Heist — Modernized Violet Palette
///
/// Same purple identity as before but tuned for a more refined, contemporary
/// look:
///   * Deeper, less reddish backgrounds (true near-black with a violet hint)
///   * Tailwind-aligned violet/fuchsia/cyan accents — better web contrast
///   * Whites carry a subtle violet undertone so cards don't feel sterile
///   * New `bgElevated` for raised cards/glass panels
///
/// Old constant names preserved so existing widgets pick up the refresh
/// without code changes.
class AppColors {
  AppColors._();

  // ============================================
  // Backgrounds (deepest -> most elevated)
  // ============================================

  /// App canvas — near-black with violet undertone.
  static const Color bgPrimary = Color(0xFF09060F);

  /// Cards, sheets, default elevated surface.
  static const Color bgSecondary = Color(0xFF150F22);

  /// Inputs, hover states, secondary surfaces.
  static const Color bgTertiary = Color(0xFF221833);

  /// Highest-elevation panels (modals, popovers, glass cards).
  static const Color bgElevated = Color(0xFF2C2147);

  // ============================================
  // Accents (violet identity)
  // ============================================

  /// Vibrant violet — primary CTA / highlight.
  /// Tailwind-aligned: violet-500.
  static const Color accentPrimary = Color(0xFFA855F7);

  /// Hover / lighter highlight — violet-400.
  static const Color accentLight = Color(0xFFC084FC);

  /// Pressed / deeper highlight — violet-700.
  static const Color accentDark = Color(0xFF7E22CE);

  /// Secondary accent — soft fuchsia (replaces hot magenta for a more
  /// refined look). Tailwind: pink-400.
  static const Color accentSecondary = Color(0xFFF472B6);

  /// Tertiary accent — cool cyan for success/info pairings. Tailwind: cyan-400.
  static const Color accentTertiary = Color(0xFF22D3EE);

  // ============================================
  // Text (subtle violet warmth, never bone-white)
  // ============================================

  /// Primary text — almost-white with a hint of violet so it sits naturally
  /// on the dark violet canvas.
  static const Color textPrimary = Color(0xFFF4EEFF);

  /// Secondary text — readable, not muddy.
  static const Color textSecondary = Color(0xFFC1B6D9);

  /// Tertiary text — labels, hints, disabled.
  static const Color textTertiary = Color(0xFF8478A0);

  // ============================================
  // Borders / dividers
  // ============================================

  /// Quiet divider on dark surfaces.
  static const Color borderSubtle = Color(0xFF2A1F40);

  /// Visible card border / outline.
  static const Color borderMedium = Color(0xFF3D2E5A);

  /// Focused / selected outline — violet primary.
  static const Color borderAccent = accentPrimary;

  // ============================================
  // Semantic colors
  // ============================================

  /// Success — cyan-400.
  static const Color success = Color(0xFF22D3EE);

  /// Subtle success-tinted background.
  static const Color successBg = Color(0xFF0F2A33);

  /// Warning — warm amber (replaces pinkish warning for clarity).
  static const Color warning = Color(0xFFF59E0B);

  /// Subtle warning-tinted background.
  static const Color warningBg = Color(0xFF332714);

  /// Error / danger — Tailwind rose-500, more refined than pure red.
  static const Color danger = Color(0xFFF43F5E);

  /// Subtle danger-tinted background.
  static const Color dangerBg = Color(0xFF331823);

  /// Info — defers to primary violet.
  static const Color info = accentPrimary;

  /// Subtle info-tinted background.
  static const Color infoBg = bgSecondary;

  // ============================================
  // Confidence indicators (NPC objectives)
  // ============================================

  /// High confidence — emerald-500.
  static const Color confidenceHigh = Color(0xFF10B981);

  /// Medium confidence — amber-400.
  static const Color confidenceMedium = Color(0xFFFBBF24);

  /// Low confidence — rose-500.
  static const Color confidenceLow = Color(0xFFF43F5E);

  /// Empty / unknown.
  static const Color confidenceEmpty = Color(0xFF4B4361);

  /// Action needed — orange-400.
  static const Color confidenceAction = Color(0xFFFB923C);

  // ============================================
  // Effects
  // ============================================

  static Color shadowPrimary = Colors.black.withValues(alpha: 0.55);

  /// Soft violet glow under primary buttons / focus rings.
  static Color glowAccent = accentPrimary.withValues(alpha: 0.35);

  /// Modal scrim.
  static Color overlay = Colors.black.withValues(alpha: 0.78);
}
