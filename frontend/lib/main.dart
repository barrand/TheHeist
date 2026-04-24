import 'package:flutter/material.dart';
import 'core/router.dart';
import 'core/theme/app_theme.dart';

void main() {
  runApp(const TheHeistApp());
}

class TheHeistApp extends StatelessWidget {
  const TheHeistApp({Key? key}) : super(key: key);

  @override
  Widget build(BuildContext context) {
    return MaterialApp.router(
      title: 'The Heist',
      debugShowCheckedModeBanner: false,
      theme: AppTheme.darkTheme,
      routerConfig: appRouter,
    );
  }
}
