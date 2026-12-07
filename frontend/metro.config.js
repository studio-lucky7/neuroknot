const { getDefaultConfig } = require('expo/metro-config');
const { withNativeWind } = require('nativewind/metro');
const path = require('node:path');

const config = withNativeWind(getDefaultConfig(__dirname), { input: './src/global.css' });

if (process.env.EXPO_PUBLIC_PREDICTION_DEMO !== '1') {
  const resolve = config.resolver.resolveRequest;
  const studySource = path.join(__dirname, 'src', 'lib', 'study.ts');
  config.resolver.resolveRequest = (context, moduleName, platform) => {
    if (moduleName === '../data/sample-study.json' && path.resolve(context.originModulePath) === studySource) {
      return { type: 'empty' };
    }
    return resolve ? resolve(context, moduleName, platform) : context.resolveRequest(context, moduleName, platform);
  };
}

module.exports = config;
