import 'package:flutter/material.dart';
import '../../core/theme/app_colors.dart';
import '../../services/websocket_service.dart';

/// Thin banner that slides into view whenever the WebSocket is mid-retry.
/// Wrap your screen body in a [Column] and drop this in as the first child
/// to get a low-effort "Reconnecting…" pill without blocking the UI.
class ConnectionStatusBanner extends StatelessWidget {
  final WebSocketService wsService;

  const ConnectionStatusBanner({super.key, required this.wsService});

  @override
  Widget build(BuildContext context) {
    return StreamBuilder<WsConnectionState>(
      stream: wsService.connectionState,
      initialData: wsService.currentConnectionState,
      builder: (context, snap) {
        final state = snap.data ?? WsConnectionState.idle;
        final data = _presentationFor(state);
        return AnimatedSwitcher(
          duration: const Duration(milliseconds: 250),
          child: data == null
              ? const SizedBox.shrink()
              : Material(
                  key: ValueKey(state),
                  color: data.color,
                  child: SafeArea(
                    bottom: false,
                    child: Padding(
                      padding: const EdgeInsets.symmetric(
                        vertical: 6,
                        horizontal: 12,
                      ),
                      child: Row(
                        mainAxisSize: MainAxisSize.min,
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          if (data.showSpinner) ...[
                            const SizedBox(
                              width: 14,
                              height: 14,
                              child: CircularProgressIndicator(
                                strokeWidth: 2,
                                valueColor:
                                    AlwaysStoppedAnimation(Colors.white),
                              ),
                            ),
                            const SizedBox(width: 8),
                          ],
                          Text(
                            data.label,
                            style: const TextStyle(
                              color: Colors.white,
                              fontSize: 13,
                              fontWeight: FontWeight.w600,
                            ),
                          ),
                        ],
                      ),
                    ),
                  ),
                ),
        );
      },
    );
  }

  _BannerData? _presentationFor(WsConnectionState state) {
    switch (state) {
      case WsConnectionState.reconnecting:
        return _BannerData(
          label: 'Reconnecting…',
          color: AppColors.warning,
          showSpinner: true,
        );
      case WsConnectionState.failed:
        return _BannerData(
          label: 'Disconnected — return to home to retry',
          color: AppColors.danger,
          showSpinner: false,
        );
      case WsConnectionState.connecting:
      case WsConnectionState.connected:
      case WsConnectionState.idle:
        return null;
    }
  }
}

class _BannerData {
  final String label;
  final Color color;
  final bool showSpinner;
  _BannerData({
    required this.label,
    required this.color,
    required this.showSpinner,
  });
}
