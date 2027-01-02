import android.app.Activity;
import android.bluetooth.BluetoothDevice;
import android.os.Build;
import android.test.FlakyTest;
import android.test.mock.MockPackageManager;
import org.apache.http.conn.routing.RouteInfo;

public final class PublicSdk extends Activity {
    int apiLevel() {
        return Build.VERSION_CODES.N_MR1;
    }

    String address(BluetoothDevice device) {
        return device.getAddress();
    }

    android.content.pm.PackageInstaller installer(MockPackageManager manager) {
        return manager.getPackageInstaller();
    }

    @FlakyTest(tolerance = 2)
    void checkRoute() {
        java.util.EnumSet.allOf(RouteInfo.LayerType.class);
    }
}
