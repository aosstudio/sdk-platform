import android.webkit.WebViewDelegate;
import android.webkit.WebViewFactoryProvider;

public final class SystemSdk {
    WebViewFactoryProvider provider;
    WebViewDelegate delegate;

    WebViewFactoryProvider.Statics statics() {
        return provider.getStatics();
    }
}
